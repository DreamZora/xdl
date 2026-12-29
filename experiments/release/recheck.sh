#!/bin/sh
# Run core acceptance from the main checkout, using the frozen second clone for the suites.
set -eu
test "$#" = 3 || { echo "usage: sh $0 WORK PREVIEW_ROOT RC2_ROOT" >&2; exit 2; }
work=$(realpath -e "$1")
preview=$(realpath -e "$2")
rc2=$(realpath -e "$3")
one="$work/one"
two="$work/two"
rev=$(git -C "$one/tree" rev-parse HEAD)
test "$rev" = "$(git -C "$two/tree" rev-parse HEAD)"
python3 -m experiments.release.build "$work" "$rev" > "$work/verified.json"
cmp experiments/release/build.json "$work/verified.json"
: "${XDL_UPDATED_YOSYS:?set to the pinned alternative Yosys}"
: "${XDL_LIBERTY:?set to the three Liberty files directory}"
run_check() {
    name=$1
    shift
    test ! -e "$work/$name.status"
    status=0
    "$@" > "$work/$name.log" 2>&1 || status=$?
    echo "$status" > "$work/$name.status"
    test "$status" = 0
}
(
    cd "$two/tree"
    exe="$one/dist/kit/xdl"
    jit="$one/jit/release/xdl"
    export XDL="$exe" XDL_COMPILER="$exe" XDL_EDITOR_COMPILER="$exe"
    run_check mismatch python3 -m experiments.stage71kit.mismatch --revision "$rev" \
        --compiler "$one/default/release/xdl" --jit "$jit" \
        --kit "$one/dist/trial.tar.gz" --receipt "$two/dist/receipt.json" \
        --old-compiler "$rc2/default/release/xdl" --old-kit "$rc2/dist/trial.tar.gz"
    run_check quick sh experiments/stage77/check.sh quick "$two"
    run_check language python3 -m experiments.stage71 --compiler "$exe" --orc "$jit" \
        --receipt "$one/f45.json" --out "$work/language" --compare
    run_check timing sh experiments/stage69/recheck.sh "$exe" "$work/timing"
    run_check forward python3 -m experiments.stage70 --compiler "$exe" --out "$work/forward" --compare
    run_check banked python3 -m experiments.stage70soft --compiler "$exe" --stdlib "$one/dist/kit/stdlib/std" \
        --extension extensions/ice40/ram --out "$work/banked" --compare
    run_check edits python3 -m experiments.stage73 --baseline "$preview/dist/kit/xdl" \
        --compiler "$exe" --out "$work/edits" --compare
)
python3 -m experiments.release.acceptance --collect "$work" --out "$work/core.json.gz"
