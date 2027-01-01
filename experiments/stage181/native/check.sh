#!/usr/bin/env bash
set -euo pipefail
python3 -B -m experiments.stage181.native.check "${1:?xumi}" "${2:?data root}" "${3:?new evidence directory}"
