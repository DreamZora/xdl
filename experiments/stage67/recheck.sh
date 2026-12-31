#!/bin/sh
# Run from the repository root with the same trusted tools and models as 65-66.
set -eu
: "${XUMI_LIBERTY:?set XUMI_LIBERTY to the SG13G2 Liberty directory}"
: "${XUMI_ICE_ROOT:?set XUMI_ICE_ROOT to the IceStorm/nextpnr/Yosys installation prefix}"
export XUMI_COMPILER="${1:-target/release/xumi}"
test -x "$XUMI_COMPILER"
mkdir -p target
work=$(mktemp -d "$PWD/target/check67-XXXXXXXX")
echo "$work"
for suite in stage67history stage67 stage67proof stage67area stage68soft stage68hard stage68 stage68models; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
for suite in stage67history stage67 stage67proof; do
    python3 -m "experiments.$suite" --compiler "$XUMI_COMPILER" --out "$work/$suite" --compare
done
python3 -m experiments.stage67area --compiler "$XUMI_COMPILER" --liberty "$XUMI_LIBERTY" --out "$work/area" --compare
echo "67 verified, including the two expected public E_PORT rejections"
for suite in soft hard; do
    python3 -m "experiments.stage68$suite" --compiler "$XUMI_COMPILER" --out "$work/$suite" --compare
done
python3 -m experiments.stage68 --soft "$work/soft" --hard "$work/hard" --compare
python3 -m experiments.stage68models --compiler "$XUMI_COMPILER" --compare
echo "68 verified, including remaining timing gaps. Artifacts in $work"
