#!/bin/bash
# Explicit host-side preparation only. Review experiments/n5/README.md first.
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p target
mkdir target/n5
revision=$(python3 -B -c 'from experiments.n5 import REV; print(REV)')
curl --fail --silent --show-error --location --proto '=https' --retry 3 --max-time 300 \
    "https://codeload.github.com/nvdla/hw/tar.gz/$revision" -o target/n5/hw.tgz
# The existing preparer checks the pinned archive before extraction, then
# verifies the exact upstream test data and generated binary trace.
python3 -B -m experiments.n5.build --prepare
