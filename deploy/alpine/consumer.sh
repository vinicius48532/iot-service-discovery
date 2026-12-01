#!/bin/sh
# Discover the servers from the consumer node.
# Usage: PROTO=all|coap|mdns|ssdp ./consumer.sh
# All clients detect the local IPv4 interface and discover servers automatically.
set -eu
[ $# -eq 0 ] || { echo "usage: [PROTO=all|coap|mdns|ssdp] $0"; exit 1; }
PROTO=${PROTO:-all}
case $PROTO in all|coap|mdns|ssdp) ;; *) echo "PROTO must be all, coap, mdns or ssdp"; exit 1;; esac
DIR=$(cd "$(dirname "$0")/../.." && pwd)
PY=$DIR/.venv/bin/python
cd "$DIR"

want() { [ "$PROTO" = all ] || [ "$PROTO" = "$1" ]; }

if want ssdp; then
  echo "##### SSDP"; "$PY" services/ssdp/client.py
fi
if want mdns; then
  echo; echo "##### mDNS"; "$PY" services/mdns/browser.py
fi
if want coap; then
  echo; echo "##### CoAP"
  "$PY" services/coap/client.py
fi
