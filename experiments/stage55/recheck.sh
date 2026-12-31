#!/bin/sh
# Run from the repository root with two trusted release builds.
set -eu
if [ "$#" -ne 2 ]; then
    echo 'usage: sh experiments/stage55/recheck.sh DEFAULT_XDL ORC_XDL' >&2
    exit 2
fi
exe=$(realpath -e "$1")
orc=$(realpath -e "$2")
mkdir -p target
work=$(mktemp -d "$PWD/target/check55-XXXXXXXX")
echo "$work"
export XUMI_COMPILER="$exe"
top=examples/stage54bind/Bank.xum
short=examples/stage54bind/short.jsonl
local_dir=examples/stage54bind/local
env -i PATH=/nonexistent "$exe" "$top" --extension "$local_dir" --sim "$short"
set -- --extension "$local_dir" --extension extensions/ice40/register
env -i PATH=/nonexistent "$exe" "$@" --emit extension-lock -o "$work/packages.lock"
set -- "$top" "$@" --extension-lock "$work/packages.lock" --device ice40
"$orc" "$@" --engine orc --sim "$short"
for mode in sv v binding; do
    env -i PATH=/nonexistent "$exe" "$@" --emit "$mode" -o "$work/Bank.$mode"
done
for suite in stage55registry stage55install stage55eda; do
    python3 -m unittest discover -s "experiments/$suite" -t .
done
python3 -m experiments.stage55install --compiler "$exe" --orc "$orc" --out "$work/install.json"
python3 -m experiments.stage55eda --compiler "$exe" --out "$work/eda" --compare
echo "55d passed. Artifacts in $work"
