#!/bin/bash
# Reference labels for the tracker-qa export. solution/derive_labels.py rebuilds them from
# /workspace/items and /workspace/logs alone (see its docstring for the procedure).
set -euo pipefail
mkdir -p /workspace/delivery
cp /solution/reference/labels.json /workspace/delivery/labels.json
