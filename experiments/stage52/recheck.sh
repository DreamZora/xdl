#!/bin/sh
# Recheck a particular default compiler and its ORC companion from the repository root.
set -eu
if [ "$#" != 3 ]; then
    echo "usage: sh $0 previous-default current-default current-orc" >&2
    exit 2
fi
old=$1
exe=$2
jit=$3
for binary in "$old" "$exe" "$jit"; do
    test -x "$binary" || { echo "not executable: $binary" >&2; exit 2; }
done
mkdir -p target
work=$(mktemp -d "$PWD/target/check52-XXXXXXXX")
echo "$work"
git rev-parse HEAD > "$work/revision"
sha256sum "$old" "$exe" "$jit" > "$work/programs"
python3 -m experiments.stage52.examples --compiler "$exe" --jit "$jit"
python3 -m experiments.stage52compat --compiler "$exe" --compare > "$work/compat.json"
python3 -m experiments.stage52editor --compiler "$exe" --compare > "$work/editor.json"
python3 -m experiments.stage52public --compiler "$exe" --orc "$jit" --jobs 4 --compare --json "$work/public.json"
python3 -m experiments.stage52public.isolate --compiler "$exe" --orc "$jit" --jobs 4 --compare --json "$work/isolated.json"
python3 -m experiments.stage52hold --compiler "$exe" --jit "$jit" --jobs 4 --compare --out "$work/hold.json"
python3 -m experiments.stage52ai --baseline "$old" --candidate "$exe" --jobs 4 --compare --out "$work/ai"
python3 -m experiments.stage52ai.cost --candidate "$exe" --report "$work/ai/results.json" --out "$work/cost.json"
cmp "$work/cost.json" experiments/stage52ai/cost.json
sha256sum -c "$work/programs"
