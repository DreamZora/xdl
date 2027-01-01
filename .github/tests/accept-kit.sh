#!/usr/bin/env bash
# Keep ordinary and static builds separate, even if run on a shared runner.
set -euo pipefail
flavor=$1
work="${RUNNER_TEMP:?}/$flavor"
target=x86_64-unknown-linux-gnu
deps=(bubblewrap strace time iverilog yosys yosys-abc)
build=(--locked --release --bin xumi)
accept=()
exe=target/release/xumi
case "$flavor" in
    default) ;;
    static-orc)
        deps+=(llvm-21-dev libzstd-dev libxml2-dev zlib1g-dev libedit-dev libffi-dev)
        build+=(--target "$target" --features llvm-orc --target-dir target/static-orc)
        export LLVM_CONFIG=llvm-config-21
        export RUSTFLAGS="-C target-feature=+crt-static"
        exe="target/static-orc/$target/release/xumi"
        accept+=(--static-orc)
        ;;
    *) echo "unknown kit: $flavor" >&2; exit 2 ;;
esac

rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
sudo apt-get update -q
sudo apt-get install -y --no-install-recommends "${deps[@]}"
cargo build "${build[@]}"
python3 -B -m experiments.stage136delivery --compiler "$exe" --out "$work" "${accept[@]}"
mkdir -p "$RUNNER_TEMP/evidence"
cp "$work/report.json" "$RUNNER_TEMP/evidence/kit.json"
git rev-parse HEAD > "$RUNNER_TEMP/evidence/revision.txt"
