#!/bin/sh
# Run from the project root with the original nextpnr-ice40 on PATH.
set -eu
if [ "$#" != 4 ]; then
    echo "usage: sh $0 xumi hx1k-rebuild icestorm-repo patched-nextpnr-ice40" >&2
    exit 2
fi
exe=$1
hx=$2
ice=$3
patched=$4
test -x "$exe" && test -x "$patched" && test -d "$hx" && test -d "$ice" || {
    echo "Check compiler, previous HX1K routes, IceStorm source and isolated nextpnr build." >&2
    exit 2
}
model="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"
mkdir -p target
work=$(mktemp -d "$PWD/target/check53-XXXXXXXX")
echo "$work"
for group in io place logic db dsp; do
    python3 -m unittest discover -s "experiments/stage53$group" -t .
done
python3 -m experiments.stage53io --build "$hx" --model "$model" --jobs 6 --out "$work/io" --compare
python3 -m experiments.stage53logic --compiler "$exe" --jobs 6
python3 -m experiments.stage53logic.fixed --compiler "$exe"
python3 -m experiments.stage53place --compiler "$exe" --jobs 6
python3 -m experiments.stage53db --compiler "$exe" --icestorm "$ice" --patched "$patched" \
    --out "$work/db" --compare
python3 -m experiments.stage53dsp --compiler "$exe" --patched "$patched" --jobs 6 \
    --out "$work/dsp" --compare
python3 -m experiments.stage53dsp.faults --build "$work/dsp" > "$work/faults.json"
cmp "$work/faults.json" experiments/stage53dsp/faults.json
python3 -m experiments.stage53dsp.routed --build "$work/dsp" --model "$model" \
    --out "$work/pins" --compare
echo "Stage 53 matched the recorded passes and failures. See $work."
