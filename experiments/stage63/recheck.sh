#!/bin/sh
# Run in the repository root, with the trusted tools and models from stages 57 and 60.
set -eu
: "${XDL_LIBERTY:?set XDL_LIBERTY to the three SG13G2 Liberty files directory}"
: "${XDL_ICE_ROOT:?set XDL_ICE_ROOT to the Yosys installation prefix}"
export XDL_COMPILER="${1:-target/release/xdl}"
test -x "$XDL_COMPILER"
mkdir -p target
work=$(mktemp -d "$PWD/target/check63-XXXXXXXX")
echo "$work"
for suite in stage63 stage63scope stage63cross stage63hold stage63edit stage63perf \
             stage64flow stage64sta stage64map stage64guard stage64ram; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
python3 -m experiments.stage63scope --compiler "$XDL_COMPILER" --keyword reset --compare
for suite in stage63 stage63hold stage63edit stage64sta; do
    python3 -m "experiments.$suite" --compiler "$XDL_COMPILER" --liberty "$XDL_LIBERTY" \
        --out "$work/$suite" --compare
done
python3 -m experiments.stage64sta.faults --design "$work/stage64sta/related" \
    --reviewed "$work/stage64sta/reviewed" --liberty "$XDL_LIBERTY" --compare
python3 -m experiments.stage64flow --compiler "$XDL_COMPILER" --out "$work/flow" --compare
python3 -m experiments.stage64flow.reset --compiler "$XDL_COMPILER" --out "$work/reset" --compare
python3 -m experiments.stage64map --design "$work/stage64sta/related" --flow "$work/flow" \
    --liberty "$XDL_LIBERTY" --out "$work/map" --compare
python3 -m experiments.stage64guard.matrix --flow "$work/flow" --map "$work/map" \
    --out "$work/guard.json" --compare
python3 -m experiments.stage64ram --compiler "$XDL_COMPILER" --compare > "$work/ram.json"
echo "63 and 64 verified. Reports in $work"
