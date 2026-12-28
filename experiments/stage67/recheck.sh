#!/bin/sh
# Run from the repository root with the same trusted tools and models as 65-66.
set -eu
: "${XDL_LIBERTY:?set XDL_LIBERTY to the SG13G2 Liberty directory}"
: "${XDL_ICE_ROOT:?set XDL_ICE_ROOT to the IceStorm/nextpnr/Yosys installation prefix}"
export XDL_COMPILER="${1:-target/release/xdl}"
test -x "$XDL_COMPILER"
mkdir -p target
work=$(mktemp -d "$PWD/target/check67-XXXXXXXX")
echo "$work"
for suite in stage67history stage67 stage67proof stage67area stage68soft stage68hard stage68 stage68models; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
for suite in stage67history stage67 stage67proof; do
    python3 -m "experiments.$suite" --compiler "$XDL_COMPILER" --out "$work/$suite" --compare
done
python3 -m experiments.stage67area --compiler "$XDL_COMPILER" --liberty "$XDL_LIBERTY" --out "$work/area" --compare
echo "67 verified, including the two expected public E_PORT rejections"
for suite in soft hard; do
    python3 -m "experiments.stage68$suite" --compiler "$XDL_COMPILER" --out "$work/$suite" --compare
done
python3 -m experiments.stage68 --soft "$work/soft" --hard "$work/hard" --compare
python3 -m experiments.stage68models --compiler "$XDL_COMPILER" --compare
echo "68 verified, including remaining timing gaps. Artifacts in $work"
