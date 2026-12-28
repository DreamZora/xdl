#!/bin/sh
# All roots and the tool environment belong to the caller. Run from the repository root.
set -eu
[ "$#" -ge 2 ] || { echo "usage: $0 build|quick|systems|device|matrix WORK [REV]" >&2; exit 2; }
d=$(realpath -m "$2")
dist="$d/dist"
exe="$dist/kit/xdl"
jit="$d/jit/release/xdl"

case "$1" in
build)
    rev=$(git rev-parse --verify "${3:-HEAD}^{commit}")
    mkdir "$d"
    git clone -q --local --no-hardlinks . "$d/tree"
    cd "$d/tree"
    git checkout -q --detach "$rev"
    git diff --exit-code
    python3 -m experiments.stage72 --out "$dist"
    cargo build --locked --release --bin xdl -j4 --target-dir "$d/default"
    cargo build --locked --release --bin xdl --features llvm-orc -j4 --target-dir "$d/jit"
    python3 -m experiments.stage51 --revision "$rev" --compiler "$d/default/release/xdl" \
        --jit "$jit" --kit "$dist/trial.tar.gz" --receipt "$dist/receipt.json" \
        --compare --json "$d/f45.json"
    exit 0 ;;
matrix)
    git clone -q --local --no-hardlinks . "$d"
    rev=$(git rev-parse --verify "${3:-HEAD}^{commit}")
    cd "$d"
    git checkout -q --detach "$rev"
    exec sh experiments/stage51/rebuild.sh ;;
esac

sha=$(python3 -m experiments.stage77 "$d" --package-only)
case "$1" in
quick)
    python3 -m unittest experiments.stage72.test_kit experiments.stage77.test_check
    python3 -m xdl_tools catalog check --std --compiler "$exe"
    python3 -m experiments.stage72mcu --compiler "$exe" --out "$d/mcu-short" --static --sha256 "$sha" --quick
    python3 -m experiments.stage72npu --compiler "$exe" --out "$d/npu-short" --static --sha256 "$sha" --quick
    python3 -m experiments.stage72fpga --compiler "$exe" --out "$d/fpga-short" \
        --report "$dist/report.json" --quick ;;
systems)
    python3 -m experiments.stage71 --compiler "$exe" --orc "$jit" --receipt "$d/f45.json" \
        --out "$d/language" --compare
    python3 -m experiments.stage72mcu --compiler "$exe" --out "$d/mcu" --static --sha256 "$sha"
    python3 -m experiments.stage72npu --compiler "$exe" --out "$d/npu" --static --sha256 "$sha"
    python3 -m experiments.stage72scale --compiler "$exe" --json "$d/scale.json" ;;
device)
    : "${XDL_ECP_ROOT:?provide ECP5 tools root}"
    sh experiments/stage69/recheck.sh "$exe" "$d/timing"
    python3 -m experiments.stage70 --compiler "$exe" --out "$d/forward" --compare
    python3 -m experiments.stage70soft --compiler "$exe" --stdlib "$dist/kit/stdlib/std" \
        --extension extensions/ice40/ram --out "$d/banked" --compare
    python3 -m experiments.stage72fpga --compiler "$exe" --ecp-root "$XDL_ECP_ROOT" \
        --report "$dist/report.json" --out "$d/fpga" ;;
*) echo "unknown suite $1" >&2; exit 2 ;;
esac
