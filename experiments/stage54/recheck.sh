#!/bin/sh
# Run from the repository root. HX1K products must come from the same compiler.
set -eu
if [ "$#" != 4 ]; then
    echo "usage: sh $0 xumi hx1k-rebuild ram-check io-check" >&2
    exit 2
fi
exe=$1
hx=$2
ram=$3
io=$4
model="${XUMI_ICE_ROOT:-/usr}/share/yosys"
test -x "$exe" && test -f "$model/ice40/cells_sim.v" && test -f "$model/xilinx/cells_sim.v" || {
    echo "Check compiler and XUMI_ICE_ROOT for the pinned iCE40 and Xilinx models." >&2
    exit 2
}
for dir in "$hx" "$ram" "$io"; do
    test -f "$dir/results.json" || { echo "missing $dir/results.json" >&2; exit 2; }
done
mkdir -p target
work=$(mktemp -d "$PWD/target/check54-XXXXXXXX")
echo "$work"
XUMI_COMPILER=$(realpath "$exe")
export XUMI_COMPILER XUMI="$XUMI_COMPILER" XUMI_EDITOR_COMPILER="$XUMI_COMPILER"
for group in experiments/stage54*/; do
    python3 -m unittest discover -s "$group" -t .
done
python3 -m experiments.stage54.paths --compiler "$exe" > "$work/paths.json"
cmp "$work/paths.json" experiments/stage54/paths-current.json
python3 -m experiments.stage54.install --compiler "$exe"
python3 -m experiments.stage54bind --compiler "$exe" --ice40 "$model/ice40/cells_sim.v" --json "$work/bind.json"
python3 -m experiments.stage54bind.boundaries --compiler "$exe"
python3 -m experiments.stage54.combine --compiler "$exe" --model "$model/ice40/cells_sim.v" --compare > "$work/combined.json"
python3 -m experiments.stage54pll --compiler "$exe" --compare > "$work/pll.json"
python3 -m experiments.stage54dsp --compiler "$exe" --out "$work/dsp" --compare
python3 -m experiments.stage53dsp.routed --build "$work/dsp" --model "$model/ice40/cells_sim.v" \
    --out "$work/pins" --compare
python3 -m experiments.stage54ram --compiler "$exe" --build "$hx" --ram "$ram" --io "$io" \
    --model "$model/ice40/cells_sim.v" --out "$work/moved" --jobs 6 --compare
python3 -m experiments.stage54local --compiler "$exe" > "$work/local.json"
python3 -m experiments.stage54other --compiler "$exe" --cells "$model/xilinx/cells_sim.v" \
    --out "$work/other" > "$work/other.json"
python3 -m experiments.stage54.compare "$exe" "$work"
echo "Stage 54 matched its recorded passes and counterexamples. See $work."
