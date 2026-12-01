"""Minimal mDNS publisher (zeroconf): anuncia um serviço na rede local.

Não recebe argumentos de linha de comando. Toda a configuração está dentro
do script. O IP local é detectado via ioctl da interface eth0 e o nome do
serviço é gerado automaticamente a partir do MAC, evitando conflitos entre
múltiplas VMs.

Use Ctrl+C para parar: o serviço é removido da rede antes de encerrar.
"""

import signal
import socket
import struct
from threading import Event

from zeroconf import IPVersion, ServiceInfo, Zeroconf

try:
    import fcntl
except ImportError:
    fcntl = None

# =============================================================================
# Configurações fixas (sem argumentos de linha de comando)
# =============================================================================
SERVICE_TYPE = "_myservice._tcp.local."
PORT = 8080
PROPERTIES = {"version": "1.0"}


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
    """Find a usable IPv4 address without falling back to loopback."""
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


def get_interface_mac(ifname="eth0"):
    """Lê o endereço MAC de uma interface via ioctl."""
    if fcntl is None:
        return None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        info = fcntl.ioctl(
            probe.fileno(),
            0x8927,  # SIOCGIFHWADDR
            struct.pack("256s", ifname.encode("utf-8")[:15]),
        )
        return ":".join("%02x" % b for b in info[18:24])
    except OSError:
        return None
    finally:
        try:
            probe.close()
        except (NameError, OSError):
            pass


def service_name_for(ip):
    mac = get_interface_mac()
    if mac:
        return f"server-{mac.replace(':', '')}"
    return f"server-{ip.replace('.', '-')}"


def main():
    ip = get_local_ip()
    service_name = service_name_for(ip)
    info = ServiceInfo(
        SERVICE_TYPE,
        f"{service_name}.{SERVICE_TYPE}",
        addresses=[socket.inet_aton(ip)],
        port=PORT,
        properties=PROPERTIES,
        server=f"{service_name}.local.",
    )

    zc = Zeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)
    zc.register_service(info)
    print(f"Published {service_name}.{SERVICE_TYPE} at {ip}:{PORT}")
    print("Press Ctrl+C to stop...")

    stop_event = Event()

    def handle_signal(_signum, _frame):
        del _signum, _frame
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        print("\nUnpublishing service...")
        try:
            zc.unregister_service(info)
        finally:
            zc.close()
        print("Done.")


if __name__ == "__main__":
    main()