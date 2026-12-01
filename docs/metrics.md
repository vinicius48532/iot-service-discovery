# Evaluation metrics

Six metrics, all extracted from packet captures taken on the consumer side (timestamps
come from the GNS3 host clock; never compute latencies from timestamps taken inside
different VMs, whose clocks are not synchronised).

**Reference time `t0`**: timestamp of the consumer's first discovery packet.
SSDP: the first M-SEARCH. mDNS: the first PTR query for `_myservice._tcp.local.`. CoAP:
the NON GET to `224.0.1.187:5683` for `/.well-known/core`.

The clients use fixed discovery windows: SSDP 7 s, mDNS 5 s, and CoAP 7 s. The protocol
timers below are part of the measured discovery time, not network latency. SSDP multicast
uses IPv4 TTL 2 by default; override it with `SSDP_MULTICAST_TTL`.

| # | Metric | Why it matters |
|---|--------|----------------|
| M1 | Discovery time | Main metric: how much each scenario delays discovery |
| M2 | Time to usable information | Differentiates protocols by number of round trips |
| M3 | Success rate | Robustness when the network degrades |
| M4 | Overhead (packets and bytes) | Network cost of each protocol |
| M5 | Application-level latency and jitter | How much of the configured jitter reaches the application |
| M6 | Arrival and departure detection | Push versus pull models |

## M1 - Discovery time

Time from `t0` to the response of the **last** server to answer (both servers discovered).
Also report the time to the **first** response.

- SSDP: first M-SEARCH to the last matching HTTP 200 response from both servers
  (`udp.port == 1900`). The client sends three M-SEARCH requests one second apart; the
  server delays each response randomly within MX=2 s. A unicast M-SEARCH without MX is
  answered within a one-second window.
- mDNS: first PTR query to the records resolving both instances (PTR, SRV, TXT, and address;
  `mdns`).
- CoAP: multicast NON GET to the last matching NON 2.05 response from both servers. Each
  server applies a random 0-5 s Leisure before responding; responses are collected without
  sequential unicast queries.

## M2 - Time to usable information

Time from `t0` until the consumer holds what it needs to reach the service (host, port, and
how to query it).

- SSDP: wait for matching M-SEARCH responses, then download and parse the XML from each
  distinct `LOCATION` (include TCP and HTTP packets, e.g. `tcp.port == 8000`). Count until
  the last XML is parsed; the current client performs these downloads after its 7 s search
  window. This is roughly one discovery round trip plus a TCP handshake and HTTP exchange
  per device.
- mDNS: PTR query until SRV, TXT, and address records provide the endpoint. The advertised
  TCP port is 8080; there is no application listener on that port, so this metric measures
  discovery information only.
- CoAP: the link-format response includes resource paths and attributes. Use each response's
  source IP and port (5683) as the endpoint; M2 is the arrival of the last matching response
  and is therefore close to M1.

These expectations are hypotheses to verify, not results.

## M3 - Success rate

Servers found (out of 2) within the fixed windows (SSDP: 7 s, mDNS: 5 s, CoAP: 7 s). For
SSDP, count a server after receiving its valid matching 200 response; for CoAP, count a
valid matching multicast response. Across repeated runs, report the percentage of runs in
which both servers were found and include the window.

## M4 - Overhead

Packets and bytes (`frame.len`) exchanged from `t0` to the end of M2, split by direction and
by multicast versus unicast. Include retransmissions and duplicate packets. Filter by
protocol port and addresses to exclude unrelated traffic (ARP, background).

Also report message sizes (mean and maximum): DNS messages are binary, SSDP uses text
headers similar to HTTP, CoAP is binary with a 4-byte header. Include CoAP discovery
multicast on `224.0.1.187:5683` and SSDP XML retrieval on TCP port 8000 where applicable.

## M5 - Application-level latency and jitter

- **RTT per exchange**: response time minus request time, on the consumer capture. CoAP:
  pair responses to the multicast request by token. SSDP: pair each response with the
  preceding M-SEARCH; mDNS: query to answer.
  Report mean, standard deviation and 95th percentile; compare with the measured RTT from the
  ping calibration.
- **Notification jitter (CoAP Observe)**: inter-arrival times of the `/sensor` notifications at
  the consumer. The server pushes a new value every second, so the expected period is 1 s. Jitter =
  standard deviation of the inter-arrival times. Compare it with the `stable` scenario to
  isolate the effect of the network from the server's own timer and Python scheduling.
- **Jitter propagation**: observed jitter divided by configured jitter (undefined for 0 ms;
  report the absolute value instead).

SSDP and mDNS exchange only a few packets per discovery, so their jitter can only be
estimated roughly in a single run; repeated runs are needed.

## M6 - Arrival and departure detection

Qualitative plus one timing per protocol:

| Event | mDNS | SSDP (ssdpy + project handling) | CoAP |
|-------|------|--------------|------|
| Server arrives while the consumer is listening | Announcements (push); time until `browser.py` prints `FOUND` | `ssdp:alive` announcement; time until the client records it | Not passively detected; discovery is client-initiated |
| Server leaves | Goodbye packet (TTL 0); time until `REMOVED` is printed | `ssdp:byebye` announcement; client removes the matching cache entry | Not passively detected |

mDNS goodbyes can be found with the filter `mdns && dns.resp.ttl == 0`. SSDP sends its
first alive after a random 0-100 ms startup delay, then repeats the complete alive set two
or three times with 200-500 ms gaps. Later sets renew at a random interval from one quarter
of `max-age` to strictly below one half; byebye is sent when the server stops. The client
counts cached devices by UUID,
and matching `ssdp:byebye` removes the UUID. It listens only during its seven-second
discovery run, so arrival/departure events outside that window are not detected by this
short-lived client.

## Extraction

```sh
# packet list with times, endpoints and sizes
tshark -r ssdp_stable_01.pcapng -Y "udp.port == 1900 || tcp.port == 8000" \
  -T fields -e frame.time_relative -e ip.src -e ip.dst -e frame.len

tshark -r mdns_stable_01.pcapng -Y mdns \
  -T fields -e frame.time_relative -e ip.src -e dns.flags.response -e dns.qry.name -e frame.len

tshark -r coap_stable_01.pcapng -Y "coap && udp.port == 5683" \
  -T fields -e frame.time_relative -e ip.src -e ip.dst -e coap.type -e coap.code -e frame.len

# totals
tshark -r file.pcapng -q -z conv,udp     # UDP conversations: packets and bytes
tshark -r file.pcapng -q -z io,phs       # protocol hierarchy

# CoAP field names available in your Wireshark version
tshark -G fields | grep -i coap
```

In the Wireshark GUI: *Statistics > Conversations*, *Protocol Hierarchy* and *I/O Graphs*.
