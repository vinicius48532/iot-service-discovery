#!/bin/sh
# Start the services in the background.
# Usage: PROTO=all|coap|mdns|ssdp ./run-server.sh
# PROTO (default: all) lets you test one protocol at a time.
set -eu
[ $# -eq 0 ] || { echo "usage: [PROTO=all|coap|mdns|ssdp] $0"; exit 1; }
PROTO=${PROTO:-all}
case $PROTO in all|coap|mdns|ssdp) ;; *) echo "PROTO must be all, coap, mdns or ssdp"; exit 1;; esac
DIR=$(cd "$(dirname "$0")/../.." && pwd)
PY=$DIR/.venv/bin/python
LOGS=$DIR/logs; RUN=$DIR/run; mkdir -p "$LOGS" "$RUN"
cd "$DIR"

want() { [ "$PROTO" = all ] || [ "$PROTO" = "$1" ]; }

start() { # $1=name  rest=command
  n=$1; shift
  nohup "$@" >"$LOGS/$n.log" 2>&1 &
  echo $! > "$RUN/$n.pid"
  echo "  $n  pid=$!"
}

echo "Starting services with automatically detected IPv4 (PROTO=$PROTO)"
if want coap; then
  start coap env PYTHONUNBUFFERED=1 "$PY" services/coap/server.py
fi
if want mdns; then
  start mdns env PYTHONUNBUFFERED=1 "$PY" services/mdns/publisher.py
fi
if want ssdp; then
  start ssdp env PYTHONUNBUFFERED=1 "$PY" services/ssdp/server.py
fi
echo "Logs in $LOGS"
