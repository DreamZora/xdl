#!/usr/bin/env bash
set -euo pipefail
python3 -B -m experiments.stage181.check "${1:?xumi}" "${2:?new evidence directory}"
