# Pitfalls and limitations

Things that can bias the comparison or break a run.

## IGMP snooping

mDNS (224.0.0.251) is always flooded by switches, while SSDP (239.255.255.250) and CoAP
multicast (224.0.1.187) depend on snooping. With snooping and no querier, SSDP "fails"
while mDNS works, and the result reflects the switch, not the protocol. Keep snooping off
(or identical) in all runs. The GNS3 built-in Ethernet switch does not snoop; other switch
images may.

## CoAP IPv4 transports

CoAP discovery uses IPv4 multicast at `224.0.1.187:5683`; the server also listens for
unicast requests on its detected IPv4 address. The client only discovers over multicast
using its own IPv4 socket; it does not create an aiocoap context for unicast access.

## mDNS name conflicts

Duplicate instance names or host names make zeroconf refuse the registration
(`NonUniqueNameException`). The publisher derives its instance name from the interface MAC
(and falls back to the IPv4 address), so cloned VMs must have unique MAC addresses.

## SSDP discovery timing

The SSDP scripts use `ssdpy` for IPv4 sockets and packet construction, with project-level
handling for UPnP M-SEARCH responses and alive/byebye announcements. Multicast TTL defaults
to 2 and can be changed with `SSDP_MULTICAST_TTL`. Responses to multicast searches are
delayed randomly within MX (capped at five seconds); unicast searches without MX are
answered within one second. The server sends two or three complete alive sets with
200-500 ms gaps, starting after 0-100 ms, and renews at a random interval from one quarter
of `max-age` to strictly below one half. Unicast `HOST` must name the
device's own IPv4 address or hostname on port 1900; multicast searches use
`239.255.255.250:1900`. The client counts devices by UUID and only tracks its configured
`DEVICE_TYPE`.
It listens for seven seconds; this is longer than its MX window but is not a full cache
lifetime.

CoRE discovery filters are applied to `href`, `rt`, `if`, and other link attributes.
Each query filter must match; a trailing `*` requests a prefix match. A multicast query
with filters that match no links intentionally receives no response.

## Protocol timers

Discovery timings include protocol/library delays as well as network delay:

- CoAP servers randomize multicast responses over 0-5 s (Leisure); the client listens for
  7 s.
- SSDP uses MX 2 s in the client (server delay 0-2 s); a unicast query without MX is
  answered within 1 s. The client listens for 7 s. Alive announcements start after 0-100
  ms, repeat two or three times with 200-500 ms gaps, and renew from one quarter of
  max-age to strictly below half.
- Zeroconf 0.154.0 adds a random 150-250 ms before its first service-registration probe,
  sends three probes 500 ms apart, then sends three registration announcements 225 ms
  apart. It may also delay/coalesce multicast responses, with aggregation windows of
  500 ms and 200 ms. The browser listens for 5 s.

Include these values in reports rather than attributing them to the emulated link.

## Emulation effects

- GNS3 links have no delay or loss by default, and QEMU CPU contention adds noise:
  absolute numbers are unrealistic, relative comparisons are fine.
- VM clocks are not synchronised: use capture timestamps from a single host.
- Where the capture point sits relative to the packet filter matters; verify it (see the
  [experiment protocol](experiment-protocol.md#applying-and-calibrating-the-filter)).
- Apply the delay filter to a single link, otherwise latency and jitter accumulate.

## Statistics

With jitter being random, one run per scenario is a very small sample. Repeat runs and
report median and 95th percentile, or state the limitation.

## Known limitations

- The services were validated on a single host without IPv6 (including a simulated second
  server). They have not been run on real Alpine nodes or through GNS3 switches.
- No multi-node Alpine/GNS3 packet-capture acceptance run has been performed.
- No DTLS or OSCORE; the services are simple mocks.
