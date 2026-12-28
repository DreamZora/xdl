#!/bin/sh
# Execute only on trusted projects, tools and packages from a complete Git checkout.
set -eu
if [ "$#" -ne 4 ]; then
    echo "usage: $0 PREVIEW RC SECOND_RC NEW_MATRIX_DIR" >&2
    exit 2
fi
old=$(realpath -e "$1")
work=$(realpath -e "$2")
replica=$(realpath -e "$3")
matrix=$(realpath -m "$4")
ref="$old/dist/kit/xdl"
exe="$work/dist/kit/xdl"
rev=$(git -C "$work/tree" rev-parse HEAD)
python3 -m experiments.stage77 "$work" --replica "$replica" > "$work/systems.json"
python3 -m experiments.stage73 --baseline "$ref" --compiler "$exe" --out "$work/edits" --compare
# The 75 runner reads library sources relative to its checkout.
git clone -q --local --no-hardlinks --no-checkout . "$work/check75"
(
    cd "$work/check75"
    git checkout -q --detach 67380794d95c453756cbf033dc91a3fe249012adfc59f443ba480bac567080b1
    python3 -m experiments.stage75 --baseline "$ref" --compiler "$exe" --orc "$work/jit/release/xdl" \
        --candidate-version 1.0.0-rc.1 --compare --out "$work/stdlib"
)
python3 -m experiments.stage76 --old "$ref" --compiler "$exe" --out "$work/upgrade"
python3 -m experiments.stage76.audit "$work/upgrade"
sh experiments/stage77matrix/recheck.sh "$rev" "$work/dist" "$matrix"

# Keep the timed runs away from the parallel system and matrix runs.
probe=examples/stage74
python3 -m experiments.stage74probe --srcdir "$old/tree" --out "$work/old-probe"
python3 -m experiments.stage74probe --srcdir "$work/tree" --out "$work/rc-probe"
sh experiments/stage74/recheck.sh "$ref" "$work/old-probe/release/$probe" \
    "$exe" "$work/rc-probe/release/$probe" "$work/paired-cost"
for pair in runs:perf paired:v1 repeat:v1-repeat; do
    cp -r "$work/paired-cost/${pair%:*}" "$work/${pair#*:}"
done
python3 -m experiments.stage77.rc "$work" "$replica" "$old" "$matrix/results.json"
