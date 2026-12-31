#!/bin/sh
# Run from the repository root with trusted tools and the fixed technology files.
set -eu
: "${XUMI_LIBERTY:?set XUMI_LIBERTY to the SG13G2 Liberty directory}"
: "${XUMI_ICE_ROOT:?set XUMI_ICE_ROOT to the IceStorm/nextpnr/Yosys installation prefix}"
export XUMI_COMPILER="${1:-target/release/xumi}"
test -x "$XUMI_COMPILER"
mkdir -p target
work=$(mktemp -d "$PWD/target/check65-XXXXXXXX")
echo "$work"
for suite in stage65flow stage65safety stage65sta stage66route stage66arcs stage66paths stage66replay stage66; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
for suite in stage65flow stage65safety; do
    python3 -m "experiments.$suite" --compiler "$XUMI_COMPILER" --out "$work/$suite" --compare
done
python3 -m experiments.stage65sta --compiler "$XUMI_COMPILER" --out "$work/sta" --liberty "$XUMI_LIBERTY" --compare
echo "65 passed"
python3 -m experiments.stage66route --compiler "$XUMI_COMPILER" --out "$work/route" --compare
lib="$XUMI_ICE_ROOT/share/fpga-icestorm/chipdb/timings_hx1k.txt"
for suite in stage66arcs stage66paths; do
    python3 -m "experiments.$suite" --routes "$work/route" --library "$lib" --compare
done
python3 -m experiments.stage66replay --routes "$work/route" --out "$work/replay" --compare
python3 -m experiments.stage66 --compiler "$XUMI_COMPILER" --out "$work/package" --compare
echo "66 matched the recorded incomplete coverage and violations. Artifacts in $work"
