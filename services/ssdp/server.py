"""SSDP server built on ssdpy with UPnP search responses and announcements."""

import os
import random
import signal
import socket
import struct
import threading
import time
import uuid
import zlib
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

from ssdpy import SSDPServer
from ssdpy.http_helper import parse_headers
from ssdpy.protocol import create_notify_payload

DEVICE_TYPE = "urn:my-domain:device:myserver:1"
SSDP_GROUP = "239.255.255.250"
SSDP_PORT = 1900
HTTP_PORT = 8000
MAX_AGE = 1800
DEFAULT_MULTICAST_TTL = 2
SERVER_HEADER = "Linux/1.0 UPnP/2.0 iot-service-discovery/0.1"
XML_NAMESPACE = "urn:schemas-upnp-org:device-1-0"

try:
    import fcntl
except ImportError:
    fcntl = None


def get_interface_ip(ifname):
    if fcntl is None:
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return socket.inet_ntoa(
            fcntl.ioctl(
                probe.fileno(),
                0x8915,
                struct.pack("256s", ifname.encode("utf-8")[:15]),
            )[20:24]
        )
    except OSError:
        return None
    finally:
        try:
            probe.close()
        except (NameError, OSError):
            pass


def get_local_ip():
    for ifname in ("eth0", "ens33", "ens38", "enp0s3", "enp0s8", "enp1s0", "wlan0"):
        ip = get_interface_ip(ifname)
        if ip and ip not in ("127.0.0.1", "0.0.0.0"):
            return ip
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))
        ip = probe.getsockname()[0]
        probe.close()
        if ip not in ("127.0.0.1", "0.0.0.0"):
            return ip
    except OSError:
        pass
    raise RuntimeError("Nenhum endereço IPv4 válido encontrado")


def configured_multicast_ttl():
    value = os.environ.get("SSDP_MULTICAST_TTL", str(DEFAULT_MULTICAST_TTL))
    try:
        ttl = int(value)
    except ValueError as error:
        raise ValueError("SSDP_MULTICAST_TTL deve ser um inteiro entre 0 e 255") from error
    if not 0 <= ttl <= 255:
        raise ValueError("SSDP_MULTICAST_TTL deve ser um inteiro entre 0 e 255")
    return ttl


def initial_alive_delay():
    return random.uniform(0, 0.1)


def alive_burst_size():
    return random.randint(2, 3)


def alive_burst_interval():
    return random.uniform(0.2, 0.5)


def alive_renewal_interval(max_age=MAX_AGE):
    minimum = max_age / 4
    return minimum + random.random() * (max_age / 2 - minimum)


def send_alive_burst(ssdp_server, stop_event):
    burst_size = alive_burst_size()
    for attempt in range(burst_size):
        try:
            ssdp_server.send_alive()
        except OSError as error:
            print(f"[SSDP] Falha ao anunciar alive: {error}")
        if attempt < burst_size - 1 and stop_event.wait(alive_burst_interval()):
            return


def get_interface_mac(ifname="eth0"):
    if fcntl is None:
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        info = fcntl.ioctl(
            probe.fileno(),
            0x8927,
            struct.pack("256s", ifname.encode("utf-8")[:15]),
        )
        return ":".join(f"{byte:02x}" for byte in info[18:24])
    except OSError:
        return None
    finally:
        try:
            probe.close()
        except (NameError, OSError):
            pass


def next_boot_id(state_path=None):
    if state_path is None:
        state_path = Path(__file__).with_name(".ssdp_bootid")
    state_path = Path(state_path)
    previous = 0
    if state_path.exists():
        try:
            previous = int(state_path.read_text(encoding="ascii").strip())
        except (OSError, ValueError) as error:
            raise RuntimeError(f"Não foi possível ler BOOTID em {state_path}: {error}") from error

    boot_id = previous + 1 if previous < 0x7FFFFFFF else 1
    temporary_path = state_path.with_name(state_path.name + ".tmp")
    try:
        temporary_path.write_text(f"{boot_id}\n", encoding="ascii")
        os.replace(temporary_path, state_path)
    except OSError as error:
        raise RuntimeError(f"Não foi possível persistir BOOTID em {state_path}: {error}") from error
    return boot_id


def build_description_xml(device_id, friendly_name, config_id):
    root = ElementTree.Element(f"{{{XML_NAMESPACE}}}root", {"configId": str(config_id)})
    spec_version = ElementTree.SubElement(root, f"{{{XML_NAMESPACE}}}specVersion")
    ElementTree.SubElement(spec_version, f"{{{XML_NAMESPACE}}}major").text = "2"
    ElementTree.SubElement(spec_version, f"{{{XML_NAMESPACE}}}minor").text = "0"
    device = ElementTree.SubElement(root, f"{{{XML_NAMESPACE}}}device")
    for name, value in (
        ("deviceType", DEVICE_TYPE),
        ("friendlyName", friendly_name),
        ("manufacturer", "IoT Service Discovery"),
        ("modelName", "SSDP Discovery Device"),
        ("UDN", f"uuid:{device_id}"),
    ):
        ElementTree.SubElement(device, f"{{{XML_NAMESPACE}}}{name}").text = value
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def config_id_for_description(device_id, friendly_name):
    without_config = build_description_xml(device_id, friendly_name, 0)
    return zlib.crc32(without_config) % 0xFFFFFF + 1


def parse_search_request(data, is_unicast=False, local_ip=None, hostname=None):
    try:
        headers = parse_headers(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not data.startswith(b"M-SEARCH * HTTP/1.1\r\n"):
        return None
    host_header = headers.get("host", "").lower()
    if is_unicast:
        local_hostname = (hostname or socket.gethostname()).lower()
        valid_hosts = {
            f"{address.lower()}:{SSDP_PORT}"
            for address in (local_ip, local_hostname)
            if address
        }
        if host_header not in valid_hosts:
            return None
    elif host_header != f"{SSDP_GROUP}:{SSDP_PORT}":
        return None
    if headers.get("man", "").strip('"').lower() != "ssdp:discover":
        return None
    target = headers.get("st")
    if not target:
        return None
    if "mx" not in headers:
        if not is_unicast:
            return None
        # UPnP DA 2.0 permits unicast M-SEARCH without MX; answer within 1 s.
        mx = 1
    else:
        try:
            mx = int(headers["mx"])
        except ValueError:
            return None
    if mx < 1:
        return None
    return target, min(mx, 5)


def search_targets(search_target, device_id):
    uuid_target = f"uuid:{device_id}"
    targets = (
        ("upnp:rootdevice", f"{uuid_target}::upnp:rootdevice"),
        (uuid_target, uuid_target),
        (DEVICE_TYPE, f"{uuid_target}::{DEVICE_TYPE}"),
    )
    if search_target.lower() == "ssdp:all":
        return targets
    return tuple((target, usn) for target, usn in targets if target == search_target)


def build_search_response(target, usn, location, boot_id, config_id):
    headers = (
        f"CACHE-CONTROL: max-age={MAX_AGE}",
        f"DATE: {formatdate(usegmt=True)}",
        "EXT:",
        f"LOCATION: {location}",
        f"SERVER: {SERVER_HEADER}",
        f"ST: {target}",
        f"USN: {usn}",
        f"BOOTID.UPNP.ORG: {boot_id}",
        f"CONFIGID.UPNP.ORG: {config_id}",
    )
    return ("\r\n".join(("HTTP/1.1 200 OK", *headers, "", ""))).encode("ascii")


def build_byebye(target, usn, boot_id, config_id):
    headers = (
        f"HOST: {SSDP_GROUP}:{SSDP_PORT}",
        f"NT: {target}",
        "NTS: ssdp:byebye",
        f"USN: {usn}",
        f"BOOTID.UPNP.ORG: {boot_id}",
        f"CONFIGID.UPNP.ORG: {config_id}",
    )
    return ("\r\n".join(("NOTIFY * HTTP/1.1", *headers, "", ""))).encode("ascii")


class UPnPSSDPServer(SSDPServer):
    def __init__(
        self,
        device_id,
        location,
        local_ip,
        boot_id,
        config_id,
        multicast_ttl=DEFAULT_MULTICAST_TTL,
    ):
        self.device_id = device_id
        self.local_ip = local_ip
        self.hostname = socket.gethostname()
        self.boot_id = boot_id
        self.config_id = config_id
        self.targets = search_targets("ssdp:all", device_id)
        super().__init__(
            self.targets[2][1],
            proto="ipv4",
            device_type=DEVICE_TYPE,
            address=local_ip,
            location=location,
            max_age=MAX_AGE,
            extra_fields={
                "SERVER": SERVER_HEADER,
                "BOOTID.UPNP.ORG": str(boot_id),
                "CONFIGID.UPNP.ORG": str(config_id),
            },
        )
        self.sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_IF,
            socket.inet_aton(local_ip),
        )
        self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, multicast_ttl)
        packet_info_option = getattr(socket, "IP_PKTINFO", None)
        self._packet_info_enabled = False
        if packet_info_option is not None and hasattr(self.sock, "recvmsg"):
            try:
                self.sock.setsockopt(socket.IPPROTO_IP, packet_info_option, 1)
                self._packet_info_enabled = True
            except OSError:
                pass
        self.sock.settimeout(0.5)
        self._timers = []
        self._timer_lock = threading.Lock()

    def on_recv(self, data, address, is_unicast=False):
        search = parse_search_request(
            data,
            is_unicast=is_unicast,
            local_ip=self.local_ip,
            hostname=self.hostname,
        )
        if search is None:
            return
        requested_target, mx = search
        for target, usn in search_targets(requested_target, self.device_id):
            timer = threading.Timer(
                random.random() * mx,
                self._send_search_response_and_remove_timer,
                args=(target, usn, address),
            )
            timer.daemon = True
            with self._timer_lock:
                self._timers.append(timer)
            timer.start()

    def _send_search_response_and_remove_timer(self, target, usn, address):
        try:
            self._send_search_response(target, usn, address)
        finally:
            with self._timer_lock:
                self._timers.remove(threading.current_thread())

    def _send_search_response(self, target, usn, address):
        try:
            self.sock.sendto(
                build_search_response(target, usn, self.location, self.boot_id, self.config_id),
                address,
            )
        except OSError as error:
            print(f"[SSDP] Falha ao responder {address}: {error}")

    def serve_forever(self):
        while not self.stopped:
            try:
                is_unicast = False
                if self._packet_info_enabled:
                    data, ancillary, _, address = self.sock.recvmsg(
                        8192, socket.CMSG_SPACE(struct.calcsize("I4s4s"))
                    )
                    for level, kind, packet_info in ancillary:
                        if level == socket.IPPROTO_IP and kind == socket.IP_PKTINFO:
                            _, _, destination = struct.unpack("I4s4s", packet_info[:12])
                            is_unicast = destination != socket.inet_aton(SSDP_GROUP)
                            break
                else:
                    data, address = self.sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                if self.stopped:
                    break
                raise
            self.on_recv(data, address, is_unicast=is_unicast)

    def shutdown(self):
        self.stopped = True
        with self._timer_lock:
            timers = list(self._timers)
        for timer in timers:
            timer.cancel()

    def send_alive(self):
        for target, usn in self.targets:
            packet = create_notify_payload(
                host=f"{SSDP_GROUP}:{SSDP_PORT}",
                nt=target,
                usn=usn,
                location=self.location,
                max_age=MAX_AGE,
                extra_fields={
                    "SERVER": SERVER_HEADER,
                    "BOOTID.UPNP.ORG": str(self.boot_id),
                    "CONFIGID.UPNP.ORG": str(self.config_id),
                },
            )
            self.sock.sendto(packet, (SSDP_GROUP, SSDP_PORT))

    def send_byebye(self):
        for target, usn in self.targets:
            self.sock.sendto(
                build_byebye(target, usn, self.boot_id, self.config_id),
                (SSDP_GROUP, SSDP_PORT),
            )


class DescriptionHandler(BaseHTTPRequestHandler):
    xml = b""
    server_version = "iot-service-discovery/0.1"
    sys_version = ""

    def do_GET(self):
        if self.path != "/description.xml":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(self.xml)))
        self.end_headers()
        self.wfile.write(self.xml)

    def log_message(self, format_string, *args):
        print(f"[HTTP] {format_string % args}")


def main():
    local_ip = get_local_ip()
    mac = get_interface_mac() or local_ip.replace(".", "-")
    friendly_name = f"server-{mac.replace(':', '')}"
    device_id = uuid.uuid5(uuid.NAMESPACE_DNS, friendly_name)
    boot_id = next_boot_id()
    config_id = config_id_for_description(device_id, friendly_name)
    location = f"http://{local_ip}:{HTTP_PORT}/description.xml"

    DescriptionHandler.xml = build_description_xml(device_id, friendly_name, config_id)
    ssdp_server = UPnPSSDPServer(
        device_id,
        location,
        local_ip,
        boot_id,
        config_id,
        multicast_ttl=configured_multicast_ttl(),
    )
    http_server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), DescriptionHandler)
    http_server.daemon_threads = True
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()
    stop_event = threading.Event()

    def handle_signal(signum, frame):
        stop_event.set()

    def serve_ssdp():
        try:
            ssdp_server.serve_forever()
        except OSError as error:
            print(f"[SSDP] Servidor interrompido por erro: {error}")
            stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    server_thread = threading.Thread(target=serve_ssdp, daemon=True)
    server_thread.start()
    print(f"SSDP server for {friendly_name} at {local_ip}")
    print(f"Description: {location}; BOOTID={boot_id} CONFIGID={config_id}")

    try:
        if stop_event.wait(initial_alive_delay()):
            return
        while not stop_event.is_set():
            send_alive_burst(ssdp_server, stop_event)
            stop_event.wait(alive_renewal_interval())
    finally:
        try:
            ssdp_server.send_byebye()
        except OSError as error:
            print(f"[SSDP] Falha ao anunciar byebye: {error}")
        ssdp_server.shutdown()
        server_thread.join(timeout=2)
        ssdp_server.sock.close()
        http_server.shutdown()
        http_server.server_close()
        http_thread.join(timeout=2)
        print("SSDP server stopped.")


if __name__ == "__main__":
    main()
