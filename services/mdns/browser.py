"""Minimal mDNS browser (zeroconf): encontra serviços anunciados na rede local.

Não recebe argumentos de linha de comando. Toda a configuração está dentro
do script. O IP local é detectado via ioctl da interface eth0 (útil em QEMU/GNS3).

Use Ctrl+C para parar antes do tempo limite.
"""

import signal
import socket
import struct
from threading import Event

from zeroconf import IPVersion, ServiceBrowser, ServiceListener, Zeroconf

try:
    import fcntl
except ImportError:
    fcntl = None

# =============================================================================
# Configurações fixas (sem argumentos de linha de comando)
# =============================================================================
SERVICE_TYPE = "_myservice._tcp.local."
LISTEN_SECONDS = 5  # Discovery window used for the protocol comparison


def get_interface_ip(ifname):
    """Lê o IP de uma interface via ioctl (sem depender de DNS/internet)."""
    if fcntl is None:
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        return socket.inet_ntoa(
            fcntl.ioctl(
                probe.fileno(),
                0x8915,  # SIOCGIFADDR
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
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            ip = probe.getsockname()[0]
        if ip not in ("127.0.0.1", "0.0.0.0"):
            return ip
    except OSError:
        pass
    raise RuntimeError("Nenhum endereço IPv4 válido encontrado")


class Listener(ServiceListener):
    def _print_service(self, zc, service_type, name, event):
        info = zc.get_service_info(service_type, name)
        if info is not None:
            addresses = info.parsed_addresses()
            addr_str = ", ".join(addresses) if addresses else "?"
            print(f"{event:<7} {name}  {addr_str}:{info.port}  {info.properties}")
        else:
            print(f"{event:<7} {name}  (service details not available)")

    def add_service(self, zc, service_type, name):
        self._print_service(zc, service_type, name, "FOUND")

    def remove_service(self, _zc, _service_type, name):
        del _zc, _service_type
        print(f"REMOVED {name}")

    def update_service(self, zc, service_type, name):
        self._print_service(zc, service_type, name, "UPDATED")


def main():
    ip = get_local_ip()
    print(f"mDNS browser listening on interface IP: {ip}")
    print(f"Browsing for {SERVICE_TYPE} for {LISTEN_SECONDS} seconds...")
    print("Press Ctrl+C to stop early.\n")

    zc = Zeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)
    listener = Listener()
    browser = ServiceBrowser(zc, SERVICE_TYPE, listener)

    stop_event = Event()

    def handle_signal(_signum, _frame):
        del _signum, _frame
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        stop_event.wait(LISTEN_SECONDS)
    finally:
        print("\nClosing mDNS browser...")
        try:
            browser.cancel()
        finally:
            zc.close()
        print("Done.")


if __name__ == "__main__":
    main()