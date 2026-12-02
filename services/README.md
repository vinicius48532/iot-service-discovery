# Services

Six short, commented scripts: one server and one client per protocol. Read the top of each
file: it says what the script does and how to run it.

| Protocol | Library  | Server                | Client              |
|----------|----------|-----------------------|---------------------|
| CoAP     | aiocoap  | `coap/server.py`      | `coap/client.py`    |
| mDNS     | zeroconf | `mdns/publisher.py`   | `mdns/browser.py`   |
| SSDP     | ssdpy    | `ssdp/server.py`      | `ssdp/client.py`    |

## How to run

```bash
uv sync

# servers; all scripts detect a usable LAN IPv4 address
uv run services/coap/server.py
uv run services/mdns/publisher.py
uv run services/ssdp/server.py

# clients; discovery is multicast and needs no server addresses
uv run services/coap/client.py
uv run services/mdns/browser.py                   # listens for 5 s
uv run services/ssdp/client.py
```

On the Alpine nodes you normally do not call these directly: use the scripts in
`deploy/alpine/` (see [`docs/gns3-setup.md`](../docs/gns3-setup.md)).

## What each one does

- **CoAP server**: a small web-like server over UDP with three resources:
  `/.well-known/core` (list of resources, the CoAP discovery), `/time` (current time) and
  `/sensor` (fake temperature). A client can *observe* `/sensor` and then the server pushes a
  new value every second.
- **CoAP client**: discovers servers via multicast and prints each server's address and
  advertised resource links; it does not access the resources.
- **mDNS publisher**: announces a MAC-derived instance of `_myservice._tcp.local.` on the
  LAN. On Ctrl+C or SIGTERM it announces that the service is gone ("goodbye").
- **mDNS browser**: listens for announcements and prints `FOUND` / `REMOVED` lines.
- **SSDP server**: uses `ssdpy` for its IPv4 SSDP socket and `ssdp:alive` announcements,
  answers valid M-SEARCH requests with HTTP 200 responses, and serves the UPnP device
  description at `/description.xml`. It sends `ssdp:byebye` when stopped.
- **SSDP client**: uses `ssdpy` to construct M-SEARCH packets, accepts matching device
  responses for `DEVICE_TYPE`, tracks devices by UUID and BOOTID, listens for matching
  alive/byebye announcements, and parses the device descriptions.

## Good to know

- SSDP uses MX-limited random response delays; unicast M-SEARCH without MX is answered
  within one second. Multicast TTL defaults to 2 and is configurable with
  `SSDP_MULTICAST_TTL`. Alive sets start after 0-100 ms, repeat two or three times with
  200-500 ms gaps, and renew at a randomized interval from one quarter to below half of
  `max-age`. The client
  listens for alive and byebye notifications during its fixed seven-second discovery
  window.
- CoAP `/.well-known/core` supports RFC 6690 filters for `href`, `rt`, `if`, and extension
  attributes. Multiple filters are combined; a trailing `*` matches a value prefix, and
  multicast requests with no matching links receive no response.
- mDNS advertises TCP port 8080 for discovery testing; no application is listening on that
  port.
- CoAP sends NON GET discovery requests to `224.0.1.187:5683`, collects responses for 7 s,
  then prints the responding servers and their resource links.
- The service port numbers are fixed in the code: CoAP 5683 (UDP), mDNS service 8080
  (advertised only, nothing listens there), SSDP description 8000 (HTTP).
