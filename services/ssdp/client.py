"""SSDP client built on ssdpy with response validation and notification cache."""

import select
import socket
import struct
import time
import urllib.request
from urllib.parse import urlparse
from xml.etree import ElementTree

from ssdpy import SSDPClient
from ssdpy.constants import ipv4_multicast_ip
from ssdpy.http_helper import parse_headers
from ssdpy.protocol import create_msearch_payload

DEVICE_TYPE = "urn:my-domain:device:myserver:1"
SSDP_GROUP = ipv4_multicast_ip
SSDP_PORT = 1900
SEARCH_TIMEOUT = 7.0
XML_TIMEOUT = 3
NUM_SEARCHES = 3
SEARCH_INTERVAL = 1.0
MX = 2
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


def parse_search_response(data, expected_target=DEVICE_TYPE):
    try:
        headers = parse_headers(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not data.startswith(b"HTTP/1.1 200 OK\r\n"):
        return None
    if headers.get("st") != expected_target:
        return None
    if (
        not device_uuid_from_usn(headers.get("usn", ""), expected_target)
        or not headers.get("location")
    ):
        return None
    return headers


def device_uuid_from_usn(usn, expected_target=DEVICE_TYPE):
    uuid_target, separator, advertised_target = usn.partition("::")
    if not separator or advertised_target != expected_target:
        return None
    if not uuid_target.startswith("uuid:") or not uuid_target[5:]:
        return None
    return uuid_target[5:]


def parse_notification(data, expected_target=DEVICE_TYPE):
    try:
        headers = parse_headers(data)
    except (ValueError, UnicodeDecodeError):
        return None
    if not data.startswith(b"NOTIFY * HTTP/1.1\r\n"):
        return None
    if headers.get("nts", "").lower() not in ("ssdp:alive", "ssdp:byebye"):
        return None
    if headers.get("nt") != expected_target:
        return None
    if not device_uuid_from_usn(headers.get("usn", ""), expected_target):
        return None
    return headers


def update_device_cache(cache, headers, address, max_age, now=None):
    device_id = device_uuid_from_usn(headers.get("usn", ""))
    if device_id is None:
        return None, False, None
    previous = cache.get(device_id)
    previous_boot_id = previous.get("boot_id") if previous else None
    cache[device_id] = {
        "usn": headers["usn"],
        "target": headers.get("st", headers.get("nt", DEVICE_TYPE)),
        "location": headers.get("location"),
        "boot_id": headers.get("bootid.upnp.org"),
        "ip": address[0],
        "expires": (time.monotonic() if now is None else now) + max_age,
    }
    return device_id, previous is None, previous_boot_id


def remove_device_from_cache(cache, usn):
    device_id = device_uuid_from_usn(usn)
    if device_id is None:
        return None
    return cache.pop(device_id, None)


def build_msearch():
    payload = create_msearch_payload(
        f"{SSDP_GROUP}:{SSDP_PORT}",
        DEVICE_TYPE,
        MX,
    )
    return payload.replace(
        b"\r\n\r\n",
        b"\r\nCPFN.UPNP.ORG: iot-service-consumer\r\n\r\n",
    )


def max_age_from_headers(headers):
    for directive in headers.get("cache-control", "").split(","):
        name, separator, value = directive.strip().partition("=")
        if separator and name.strip().lower() == "max-age":
            try:
                return max(0, int(value.strip().strip('"')))
            except ValueError:
                return None
    return None


def description_fields(xml_data):
    root = ElementTree.fromstring(xml_data)
    namespace = f"{{{XML_NAMESPACE}}}"
    device = root.find(f"{namespace}device")
    if device is None:
        raise ValueError("A descrição UPnP não contém um elemento device")
    return {
        "deviceType": device.findtext(f"{namespace}deviceType", default=""),
        "friendlyName": device.findtext(f"{namespace}friendlyName", default=""),
        "manufacturer": device.findtext(f"{namespace}manufacturer", default=""),
        "modelName": device.findtext(f"{namespace}modelName", default=""),
        "UDN": device.findtext(f"{namespace}UDN", default=""),
    }


def setup_listener(local_ip):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
    sock.bind(("", SSDP_PORT))
    sock.setsockopt(
        socket.IPPROTO_IP,
        socket.IP_ADD_MEMBERSHIP,
        socket.inet_aton(SSDP_GROUP) + socket.inet_aton(local_ip),
    )
    return sock


def fetch_description(location):
    parsed = urlparse(location)
    if parsed.scheme != "http" or not parsed.hostname:
        raise ValueError(f"LOCATION inválido: {location}")
    with urllib.request.urlopen(location, timeout=XML_TIMEOUT) as response:
        return description_fields(response.read())


def main():
    local_ip = get_local_ip()
    listener = setup_listener(local_ip)
    ssdp_client = SSDPClient(proto="ipv4", ttl=2, timeout=SEARCH_TIMEOUT, address=local_ip)
    ssdp_client.sock.setsockopt(
        socket.IPPROTO_IP,
        socket.IP_MULTICAST_IF,
        socket.inet_aton(local_ip),
    )
    ssdp_client.sock.setblocking(False)

    deadline = time.monotonic() + SEARCH_TIMEOUT
    next_search = time.monotonic()
    searches_sent = 0
    cache = {}
    print(f"Buscando {DEVICE_TYPE} na interface {local_ip}...")

    try:
        while time.monotonic() < deadline:
            now = time.monotonic()
            for key, record in list(cache.items()):
                if record["expires"] <= now:
                    del cache[key]
                    print(f"[REMOVED] {record['usn']} expirou")

            if searches_sent < NUM_SEARCHES and now >= next_search:
                ssdp_client.send(build_msearch())
                searches_sent += 1
                next_search += SEARCH_INTERVAL
                print(f"[SSDP] Busca {searches_sent}/{NUM_SEARCHES} enviada")

            wait_for = min(0.25, deadline - now)
            readable, _, _ = select.select([listener, ssdp_client.sock], [], [], max(0, wait_for))
            for source in readable:
                try:
                    data, address = source.recvfrom(8192)
                except OSError as error:
                    print(f"[SSDP] Erro ao receber datagrama: {error}")
                    continue

                if source is ssdp_client.sock:
                    headers = parse_search_response(data)
                    if headers is None:
                        continue
                    max_age = max_age_from_headers(headers)
                    if max_age is None:
                        continue
                    device_id, is_new, previous_boot_id = update_device_cache(
                        cache, headers, address, max_age
                    )
                    if (
                        previous_boot_id
                        and headers.get("bootid.upnp.org")
                        and previous_boot_id != headers["bootid.upnp.org"]
                    ):
                        print(
                            f"[RESTARTED] {device_id}: BOOTID "
                            f"{previous_boot_id} -> {headers['bootid.upnp.org']}"
                        )
                    if is_new:
                        print(
                            f"[FOUND] {headers['usn']}\n"
                            f"        LOCATION: {headers['location']}"
                        )
                else:
                    headers = parse_notification(data)
                    if headers is None:
                        continue
                    nts = headers["nts"].lower()
                    if nts == "ssdp:byebye":
                        removed = remove_device_from_cache(cache, headers["usn"])
                        if removed:
                            print(f"[REMOVED] {headers['usn']} ({headers['nt']})")
                        continue

                    max_age = max_age_from_headers(headers)
                    if max_age is None:
                        continue
                    device_id, _, previous_boot_id = update_device_cache(
                        cache, headers, address, max_age
                    )
                    boot_id = headers.get("bootid.upnp.org")
                    if previous_boot_id and boot_id and boot_id != previous_boot_id:
                        print(
                            f"[RESTARTED] {device_id}: BOOTID "
                            f"{previous_boot_id} -> {boot_id}"
                        )
                    print(f"[ALIVE] {headers['usn']} ({headers['nt']})")
    finally:
        listener.close()
        ssdp_client.sock.close()

    print(f"\n{len(cache)} dispositivo(s) SSDP em cache")
    described_locations = set()
    for record in cache.values():
        print(f"USN:      {record['usn']}")
        print(f"TARGET:   {record['target']}")
        print(f"LOCATION: {record['location'] or 'N/A'}")
        if not record["location"] or record["location"] in described_locations:
            continue
        described_locations.add(record["location"])
        try:
            fields = fetch_description(record["location"])
            print("Descrição:")
            for name, value in fields.items():
                print(f"  {name}: {value}")
        except (OSError, ValueError, ElementTree.ParseError) as error:
            print(f"Erro ao ler descrição: {error}")
        print("-" * 40)


if __name__ == "__main__":
    main()
