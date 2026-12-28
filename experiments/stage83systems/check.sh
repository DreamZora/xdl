#!/bin/sh
# Run on the designated trusted Linux toolchain. Keep the four input kits read-only.
set -eu
if [ "$#" -lt 2 ]; then
    echo "usage: sh $0 init WORK REV ONE TWO RC1 PREVIEW | LAYER WORK" >&2
    exit 2
fi
job=$1
work=$(realpath -m "$2")
if [ "$job" = init ]; then
    test "$#" = 7
    mkdir "$work"
    rev=$(git rev-parse --verify --end-of-options "$3^{commit}")
    ln -s "$(realpath -e "$4")" "$work/one"
    ln -s "$(realpath -e "$5")" "$work/two"
    ln -s "$(realpath -e "$6")" "$work/rc1"
    ln -s "$(realpath -e "$7")" "$work/preview"
    git clone -q --local --no-hardlinks --no-checkout . "$work/src"
    git -C "$work/src" checkout -q --detach "$rev"
    cp "$work/one/f45.json" "$work/f45.json"
    python3 -m unittest experiments.stage72.test_kit experiments.stage77.test_check experiments.stage77.test_rc
    python3 -m experiments.stage83systems init "$work"
    exit 0
fi
test "$#" = 2
sha=$(python3 -m experiments.stage83systems identity "$work")
if [ "$job" = archive ]; then
    exec python3 -m experiments.stage83systems archive "$work"
fi

cd "$work/src"
test -z "$(git status --porcelain)"
one=$(realpath -e "$work/one")
dist="$one/dist"
exe="$dist/kit/xdl"
jit="$one/jit/release/xdl"
export XDL="$exe" XDL_COMPILER="$exe" XDL_EDITOR_COMPILER="$exe"
unset CARGO_TARGET_DIR
case "$job" in
matrix)
    # The stage 51 and installed runs each choose their own executable.
    unset XDL XDL_COMPILER XDL_EDITOR_COMPILER
    case ${XDL_SYSTEMS_PARALLEL:-0} in
        0) sh experiments/stage77matrix/recheck.sh "$(git rev-parse HEAD)" "$dist" "$work/matrix" ;;
        1) sh experiments/stage83systems/matrix.sh "$dist" "$work/matrix" ;;
        *) echo 'XDL_SYSTEMS_PARALLEL must be 0 or 1' >&2; exit 2 ;;
    esac ;;
language)
    : "${XDL_UPDATED_YOSYS:?specify YoWASP Yosys 0.72}"
    python3 -m experiments.stage71 --compiler "$exe" --orc "$jit" --receipt "$work/f45.json" \
      --out "$work/language" --compare ;;
mcu|npu)
    python3 -m "experiments.stage72$job" --compiler "$exe" --out "$work/$job" --static --sha256 "$sha" ;;
fpga)
    : "${XDL_ECP_ROOT:?specify ECP5 tools root}"
    python3 -m experiments.stage72fpga --compiler "$exe" --ecp-root "$XDL_ECP_ROOT" --sha256 "$sha" \
      --report "$dist/report.json" --out "$work/fpga" ;;
scale)
    test ! -e "$work/scale.json"
    python3 -m experiments.stage72scale --compiler "$exe" --json "$work/scale.json"
    python3 -m experiments.stage72scale.compare experiments/stage72scale/rc.json "$work/scale.json" ;;
timing)
    sh experiments/stage69/recheck.sh "$exe" "$work/timing" ;;
forward)
    python3 -m experiments.stage70 --compiler "$exe" --out "$work/forward" --compare ;;
banked)
    python3 -m experiments.stage70soft --compiler "$exe" --stdlib "$dist/kit/stdlib/std" \
        --extension extensions/ice40/ram --out "$work/banked" --compare ;;
edits)
    # Each release is replayed against the original sealed preview edits.
    for pair in rc1:prior one:edits; do
        python3 -m experiments.stage73 --baseline "$work/preview/dist/kit/xdl" \
          --compiler "$work/${pair%:*}/dist/kit/xdl" --out "$work/${pair#*:}" --compare
    done ;;
*) echo "unknown layer $job" >&2; exit 2 ;;
esac
test -z "$(git status --porcelain)"
echo "Verified $job for $sha"
