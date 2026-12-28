#!/bin/sh
# Keep support builds out of the timing window. Inputs are trusted local kits.
set -eu
test "$#" = 5 || { echo "usage: sh $0 prepare|measure WORK RC1 RC2 REVISION" >&2; exit 2; }
work=$(realpath -e "$2")
base=$(realpath -e "$3")
test=$(realpath -e "$4")
rev=$(git rev-parse --verify --end-of-options "$5^{commit}")
old="$base/dist/kit/xdl"
new="$test/dist/kit/xdl"
probe="$work/base/release/examples/stage74"
other="$work/test/release/examples/stage74"
identity() {
    python3 -m experiments.stage83legacy.manifest "$work" "$base" "$test" "$rev"
}
prepare() {
    python3 -m experiments.stage74probe --srcdir "$1/tree" --out "$work/$2"
    exe="$1/dist/kit/xdl"
    python3 -m experiments.stage74systems --compiler "$exe" --full > "$work/$2-full.json"
    python3 -m experiments.stage74probe.verify --compiler "$exe" \
        --probe "$work/$2/release/examples/stage74" > "$work/$2-probe.json"
    python3 -m experiments.stage67area --compiler "$exe" --liberty "$XDL_LIBERTY" --out "$work/area-$2"
}

case "$1" in
prepare)
    : "${XDL_LIBERTY:?set XDL_LIBERTY to the SG13G2 three-corner libraries}"
    export CARGO_BUILD_JOBS=3
    prepare "$base" base > "$work/base.log" 2>&1 &
    pid=$!
    status=0
    prepare "$test" test > "$work/test.log" 2>&1 &
    wait "$!" || status=1
    wait "$pid" || status=1
    [ "$status" -eq 0 ] || { echo "inspect base.log and test.log" >&2; exit 1; }
    identity > "$work/identity.json"
    echo "Built both probes and ran area, full-system and fault controls"
    ;;
measure)
    identity > "$work/before.json"
    cmp "$work/before.json" "$work/identity.json"
    python3 -m experiments.stage74.fallback --compiler "$old" --candidate "$new" \
        --cpu 10 --out "$work/fallback.json"
    python3 -m experiments.stage74 --compiler "$old" --probe "$probe" \
        --candidate "$new" --candidate-probe "$other" --cpu 9,10,11,12 --out "$work/runs"
    python3 -m experiments.stage74.support --work "$work" --out "$work/runs"
    python3 -m experiments.stage83legacy.focus "$work" "$old" "$new"
    python3 -m experiments.stage74 --check "$work/runs" --compiler "$old" --candidate "$new"
    for label in paired repeat; do
        second=$new
        if [ "$label" = repeat ]; then second=$old; fi
        python3 -m experiments.stage74edits --compiler "$old" --candidate "$second" \
            --cpu 10 --out "$work/$label"
        python3 -m experiments.stage74edits --check "$work/$label"
    done
    identity > "$work/end.json"
    cmp "$work/end.json" "$work/identity.json"
    ;;
*) echo "unknown step $1" >&2; exit 2 ;;
esac
