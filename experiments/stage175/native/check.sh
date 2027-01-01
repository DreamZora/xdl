#!/usr/bin/env bash
# Host-side reference checks are deliberately separate from image production.
set -euo pipefail
python3 -B -m experiments.stage175.native.check "${1:?xumi}" "${2:?device data root}" "${3:?new evidence directory}"
