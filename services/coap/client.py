"""CoAP multicast client for automatic server discovery."""

import asyncio
import os
import random
import socket
import struct

import aiocoap
from aiocoap import Code, Context, Message
from aiocoap.numbers.types import NON
from aiocoap.util.linkformat import parse

try:
    import fcntl
except ImportError:
    fcntl = None

COAP_PORT = 5683
MCAST_GROUP = "224.0.1.187"
DISCOVERY_WINDOW = 7.0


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


def parse_link_format(payload):
    try:
        return parse(payload.decode("utf-8"))
    except Exception:
        return None


async def receive_datagram(sock, timeout):
    loop = asyncio.get_running_loop()
    return await asyncio.wait_for(loop.sock_recvfrom(sock, 2048), timeout)


async def discover_multicast(local_ip):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.bind((local_ip, 0))
    sock.setsockopt(
        socket.IPPROTO_IP,
        socket.IP_ADD_MEMBERSHIP,
        socket.inet_aton(MCAST_GROUP) + socket.inet_aton(local_ip),
    )

    token = os.urandom(4)
    request = Message(
        code=Code.GET,
        uri=f"coap://{MCAST_GROUP}:{COAP_PORT}/.well-known/core",
        transport_tuning=aiocoap.Unreliable,
        _mid=random.randrange(1, 0x10000),
        _mtype=NON,
        _token=token,
    )

    loop = asyncio.get_running_loop()
    await loop.sock_sendto(sock, request.encode(), (MCAST_GROUP, COAP_PORT))
    print(f"[Multicast] Enviando NON GET /.well-known/core para {MCAST_GROUP}:{COAP_PORT}")

    found = {}
    deadline = loop.time() + DISCOVERY_WINDOW

    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        try:
            data, addr = await receive_datagram(sock, remaining)
        except asyncio.TimeoutError:
            break
        except OSError:
            break

        try:
            response = Message.decode(data)
        except Exception as error:
            print(f"[Multicast] Datagrama malformado ignorado de {addr}: {error}")
            continue

        if response.mtype != NON:
            print(f"[Multicast] Resposta rejeitada de {addr}: tipo não-NON ({response.mtype})")
            continue
        if response.token != token:
            print(f"[Multicast] Resposta rejeitada de {addr}: token diferente")
            continue
        if response.code != Code.CONTENT:
            print(f"[Multicast] Resposta rejeitada de {addr}: código {response.code}")
            continue
        try:
            if response.opt.content_format != 40:
                print(f"[Multicast] Resposta rejeitada de {addr}: Content-Format {response.opt.content_format}")
                continue
        except AttributeError:
            print(f"[Multicast] Resposta rejeitada de {addr}: sem Content-Format")
            continue

        link_format = parse_link_format(response.payload)
        if link_format is None:
            print(f"[Multicast] Resposta rejeitada de {addr}: link-format inválido")
            continue

        key = (addr[0], addr[1])
        found[key] = link_format

    sock.close()
    return [{"ip": ip, "port": port, "resources": link_format}
            for (ip, port), link_format in found.items()]


async def access_resource(ctx, ip, port, path):
    uri = f"coap://{ip}:{port}{path}"
    req = Message(code=Code.GET, uri=uri)
    try:
        response = await asyncio.wait_for(ctx.request(req).response, timeout=5)
        print(f"GET {path} de {ip}:{port} -> {response.code}: {response.payload.decode(errors='replace')}")
    except Exception as error:
        print(f"Erro ao acessar {path} em {ip}:{port}: {error}")


async def observe_resource(ctx, ip, port, path):
    uri = f"coap://{ip}:{port}{path}"
    request = Message(code=Code.GET, uri=uri, observe=0)
    try:
        pending = ctx.request(request)
        first = await asyncio.wait_for(pending.response, timeout=5)
        print(f"OBSERVE {path} de {ip}:{port} -> {first.code}: {first.payload.decode(errors='replace')}")
        count = 0
        async for update in pending.observation:
            print(f"OBSERVE {path} de {ip}:{port} -> {update.code}: {update.payload.decode(errors='replace')}")
            count += 1
            if count >= 4:
                pending.observation.cancel()
                break
    except Exception as error:
        print(f"Erro no observe de {path} em {ip}:{port}: {error}")


async def consume_discovered_servers(ctx, servers):
    for server in servers:
        ip = server["ip"]
        port = server["port"]
        print(f"\nConsumindo serviços de {ip}:{port}")
        for link in server["resources"].links:
            path = link.href
            if not path.startswith("/"):
                print(f"Recurso CoAP ignorado: caminho relativo inválido {path!r}")
                continue

            attributes = dict(link.attr_pairs)
            if "obs" in attributes:
                await observe_resource(ctx, ip, port, path)
            else:
                await access_resource(ctx, ip, port, path)


async def main():
    local_ip = get_local_ip()
    ctx = await Context.create_client_context(transports=["simple6"])
    print(f"IP local detectado: {local_ip}")
    found = await discover_multicast(local_ip)

    if not found:
        print("Nenhum servidor CoAP encontrado via multicast.")
        await ctx.shutdown()
        return

    print(f"\n{len(found)} servidor(es) descoberto(s):")
    for server in found:
        print(f"  - {server['ip']}:{server['port']}")
        for link in server["resources"].links:
            print(f"      {link}")

    try:
        await consume_discovered_servers(ctx, found)
    finally:
        await ctx.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
