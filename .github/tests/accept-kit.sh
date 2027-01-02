#!/usr/bin/env bash
# Keep ordinary and static builds separate, even if run on a shared runner.
set -euo pipefail
deps=(bubblewrap strace time iverilog yosys yosys-abc)
case "$1" in
    default|static-orc) flavors=("$1") ;;
    paired) flavors=(default static-orc); deps+=(jq) ;;
    *) echo "unknown kit: $1" >&2; exit 2 ;;
esac
if [[ $1 != default ]]; then
    deps+=(llvm-21-dev libzstd-dev libxml2-dev zlib1g-dev libedit-dev libffi-dev)
fi

rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal
sudo apt-get update -q
sudo apt-get install -y --no-install-recommends "${deps[@]}"
evidence="${RUNNER_TEMP:?}/evidence"
mkdir -p "$evidence"
git rev-parse HEAD > "$evidence/revision.txt"
python3 -B -m unittest experiments.stage136delivery.test_trace

# Paired system checks consume both programs on this runner. Keep each build's
# flags private and run the two linkers sequentially rather than publishing kits.
for flavor in "${flavors[@]}"; do
    (
        work="$RUNNER_TEMP/$flavor"
        build=(--locked --release --bin xumi)
        accept=()
        exe=target/release/xumi
        if [[ $flavor == static-orc ]]; then
            target=x86_64-unknown-linux-gnu
            build+=(--target "$target" --features llvm-orc --target-dir target/static-orc)
            export LLVM_CONFIG=llvm-config-21
            export RUSTFLAGS="-C target-feature=+crt-static"
            exe="target/static-orc/$target/release/xumi"
            accept+=(--static-orc)
        fi
        cargo build "${build[@]}"
        status=0
        python3 -B -m experiments.stage136delivery --compiler "$exe" --out "$work" "${accept[@]}" || status=$?
        # Keep the failed call as well as the preceding raw exec records in paired jobs.
        if [[ -f "$work/exec.jsonl" ]]; then
            cp "$work/exec.jsonl" "$evidence/exec-$flavor.jsonl"
        fi
        if (( status )); then exit "$status"; fi
        test -s "$evidence/exec-$flavor.jsonl"
        report=kit.json
        if [[ $1 == paired ]]; then report="kit-$flavor.json"; fi
        cp "$work/report.json" "$evidence/$report"
    )
done
