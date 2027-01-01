#!/usr/bin/env bash
set -euo pipefail
model=$XUMI_ICE_ROOT/share/yosys/ice40/cells_sim.v
database=$XUMI_ICE_ROOT/share/nextpnr
work=$RUNNER_TEMP/evidence
# The two historical comparators use different native tool names and sandbox layouts.
cat > "$work/tools.toml" <<TOML
yosys = "$(command -v yosys)"
nextpnr = "$XUMI_PNR"
iverilog = "$(command -v iverilog)"
vvp = "$(command -v vvp)"
pack = "$(command -v icepack)"
unpack = "$(command -v iceunpack)"
model = "$model"
TOML
python3 -B -m experiments.stage135.recheck --compiler "$XUMI" --tools "$work/tools.toml" \
    --chipdb "$database" --out "$RUNNER_TEMP/hx" | tee "$work/hx.log"
for part in hx1k hx8k; do
    cp "$RUNNER_TEMP/hx/runs/$part/comparison.json" "$work/$part.json"
done
python3 -B -m experiments.stage154.check "$XUMI" "$XUMI_PNR" "$XUMI_ICE_ROOT" | tee "$work/up5k.log"
