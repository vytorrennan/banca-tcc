#!/bin/bash
# Prepare a Colab VM (CPU): HA image filesystem (pinned digest), mosquitto, Python deps, N Home Assistant instances.
#   bash vm.sh <instances>
set -e
N=${1:-2}; cd /content
command -v mosquitto >/dev/null || apt-get install -y -q mosquitto skopeo zstd >/dev/null 2>&1
service mosquitto stop >/dev/null 2>&1 || true
python3 -c "import paho.mqtt, sionna, reedsolo, cbor2, zstandard" 2>/dev/null || \
  pip install -q numpy==2.5.4 sionna-no-rt==2.2.0 paho-mqtt websocket-client requests cbor2 zstandard reedsolo rapidfuzz scipy pillow 2>&1 | tail -2
python3 iort/v2/ha.py "$N"
