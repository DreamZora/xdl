#!/usr/bin/env bash
# Run from the checkout root. XUMI_PNR identifies the router with the
# reviewed UP5K combinational timing patch, not a tool discovered on PATH.
set -euo pipefail
python3 -B -m experiments.stage175.check "${1:?xumi}" "${2:?new evidence directory}" \
    "${XUMI_PNR:?expected patched nextpnr-ice40}" "${XUMI_ICE_ROOT:-/usr}"
