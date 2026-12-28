#!/bin/sh
# Keep RC1 and its pinned public standard library separate from the F47 change.
set -eu
test "$#" = 3 || { echo "usage: sh $0 PREVIEW RC1 NEW_WORK" >&2; exit 2; }
preview=$(realpath -e "$1")
rc=$(realpath -e "$2")
mkdir "$3"
work=$(realpath -e "$3")
rev=67380794d95c453756cbf033dc91a3fe249012adfc59f443ba480bac567080b1
git clone -q --local --no-hardlinks --no-checkout . "$work/library-src"
git -C "$work/library-src" checkout -q --detach "$rev"
python3 -m experiments.stage83legacy.library "$preview" "$rc" > "$work/previous.json"
(
    cd "$work/library-src"
    exe="$rc/dist/kit/xdl"
    orc="$rc/jit/release/xdl"
    export XDL="$exe" XDL_COMPILER="$exe" XDL_EDITOR_COMPILER="$exe"
    python3 -m experiments.stage75 --baseline "$preview/dist/kit/xdl" --compiler "$exe" \
        --orc "$orc" --candidate-version 1.0.0-rc.1 --compare --out "$work/stdlib"
    python3 -m experiments.stage75.receipt --compiler "$exe" --orc "$orc" \
        --package "$rc/dist/xdl-linux-x86_64.tar.gz" --run "$work/stdlib" > "$work/library.json"
    cmp experiments/stage75/rc.json "$work/library.json"
    test -z "$(git status --porcelain)"
)
python3 -m experiments.stage83legacy.library "$preview" "$rc" > "$work/after.json"
cmp "$work/previous.json" "$work/after.json"
echo "RC1 public library and all suites reproduced"
