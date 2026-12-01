#!/bin/sh
# Install Python and the libraries into a local venv (run ONCE per node, needs internet).
set -eu
DIR=$(cd "$(dirname "$0")/../.." && pwd)
apk add --no-cache python3 py3-pip
python3 -c 'import sys; sys.version_info >= (3, 12) or sys.exit("Python 3.12 or newer is required")'
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --no-cache-dir aiocoap zeroconf ssdpy
echo "OK: venv at $DIR/.venv"
