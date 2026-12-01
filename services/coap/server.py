"""CoAP server with multicast discovery.

This script has no command-line arguments. It detects one IPv4 interface
automatically and serves the normal CoAP resources on port 5683.
"""

import asyncio
import os
import random
import signal
import socket
import struct
from datetime import datetime, timezone

import aiocoap
import aiocoap.resource as resource
from aiocoap import Code, Message
from aiocoap.numbers import ContentFormat
from aiocoap.numbers.types import NON

try:
    import fcntl
except ImportError:
    fcntl = None

PORT = 5683
MCAST_GROUP = "224.0.1.187"
DEFAULT_LEISURE = 5.0


def get_interface_ip(ifname):
    if fcntl is None:
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        address = fcntl.ioctl(
            probe.fileno(),
            0x8915,
            struct.pack("256s", ifname.encode("utf-8")[:15]),
        )[20:24]
        ip = socket.inet_ntoa(address)
        if ip not in ("127.0.0.1", "0.0.0.0"):
            return ip
    except OSError:
        return None
    finally:
        try:
            probe.close()
        except (NameError, OSError):
            pass
    return None


def get_local_ip():
    for ifname in ("eth0", "ens33", "ens38", "enp0s3", "enp0s8", "enp1s0", "wlan0"):
        ip = get_interface_ip(ifname)
        if ip:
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


class Time(resource.Resource):
    async def render_get(self, request):
        now = datetime.now(timezone.utc).isoformat()
        return Message(code=Code.CONTENT, payload=now.encode(), content_format=0)

    def get_link_description(self, request=None):
        return {"rt": "time.core", "if": "core.time", "title": "Local time"}


class Sensor(resource.ObservableResource):
    def __init__(self):
        super().__init__()
        self.value = 25.0
        self._task = None

    def start(self):
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self.update_forever())

    async def update_forever(self):
        try:
            while True:
                await asyncio.sleep(1)
                self.value = round(random.uniform(20, 30), 2)
                self.updated_state()
        except asyncio.CancelledError:
            pass

    async def render_get(self, request):
        return Message(code=Code.CONTENT, payload=str(self.value).encode(), content_format=0)

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def get_link_description(self, request=None):
        return {"rt": "temperature.sensor", "if": "sensor.single", "title": "Ambient temperature", "obs": None}


def build_discovery_link_format(site, rt_filter=None):
    links = site.get_resources_as_linkheader()

    if rt_filter:
        links.links = [
            link for link in links.links
            if rt_filter in (link.rt if isinstance(link.rt, (list, tuple)) else [link.rt])
        ]
    return str(links).encode("utf-8")


def decode_discovery_request(data):
    try:
        message = Message.decode(data)
    except Exception:
        return None

    if message.mtype != NON or message.code != Code.GET:
        return None
    if tuple(message.opt.uri_path) != (".well-known", "core"):
        return None

    rt_filter = None
    for query in message.opt.uri_query:
        if query.startswith("rt="):
            rt_filter = query[3:]
            break
    return message, rt_filter


def open_multicast_socket(local_ip):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    except (AttributeError, OSError):
        pass
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.bind((MCAST_GROUP, PORT))
    sock.setsockopt(
        socket.IPPROTO_IP,
        socket.IP_ADD_MEMBERSHIP,
        socket.inet_aton(MCAST_GROUP) + socket.inet_aton(local_ip),
    )
    return sock


async def main():
    local_ip = get_local_ip()
    site = resource.Site()
    site.add_resource([".well-known", "core"], resource.WKCResource(site.get_resources_as_linkheader))
    site.add_resource(["time"], Time())
    sensor = Sensor()
    site.add_resource(["sensor"], sensor)

    await aiocoap.Context.create_server_context(
        site,
        bind=(local_ip, PORT),
        transports=["simplesocketserver"],
    )
    mcast_sock = open_multicast_socket(local_ip)
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def handle_datagram():
        try:
            data, addr = mcast_sock.recvfrom(2048)
        except BlockingIOError:
            return
        except OSError:
            return

        decoded = decode_discovery_request(data)
        if decoded is None:
            print(f"[Multicast] Datagrama de descoberta inválido ignorado de {addr}")
            return

        request, rt_filter = decoded
        print(f"[Multicast] Descoberta válida recebida de {addr}, rt={rt_filter or '*'}")
        payload = build_discovery_link_format(site, rt_filter)
        if rt_filter and not payload:
            return

        delay = random.uniform(0.0, DEFAULT_LEISURE)

        def send_response():
            response = Message(
                code=Code.CONTENT,
                payload=payload,
                content_format=ContentFormat.LINKFORMAT,
                transport_tuning=aiocoap.Unreliable,
                _mid=random.randrange(1, 0x10000),
                _mtype=NON,
                _token=request.token,
            )
            try:
                mcast_sock.sendto(response.encode(), addr)
            except OSError:
                pass

        loop.call_later(delay, send_response)

    loop.add_reader(mcast_sock.fileno(), handle_datagram)

    sensor.start()
    print(f"CoAP server listening on {local_ip}:{PORT}")
    print(f"Multicast discovery listening on {MCAST_GROUP}:{PORT}")
    print("Resources: /.well-known/core, /time, /sensor")

    def handle_signal():
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handle_signal)
        except Exception:
            pass

    await stop_event.wait()
    loop.remove_reader(mcast_sock.fileno())
    mcast_sock.close()
    sensor.stop()
    print("\nServer stopped.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
