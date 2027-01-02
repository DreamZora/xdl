#!/usr/bin/env bash
set -euo pipefail
case ${1:-} in
    '') base=1174888b41472acfd27d274a590cb341ec9f2d2e413d65a69aaf3c0739890657 ;;
    probe) base=9db860b7c9559f03eecd5a0a1e846dcead946b1da08564731f61d3f5d81e121d ;;
    reuse)
        base=5a77f29007d5d8c472da13b7dacfd0e20d14c4101a17b7fd9ac5caad5b3f0b6e
        revision=91dd893bcd6510ae34952b35cc09d1d7920a62feebba8b523b77d95c355d0b49
        ;;
    *) echo 'Usage: run.sh [probe|reuse]' >&2; exit 2 ;;
esac
git merge-base --is-ancestor "$base" HEAD
root=$RUNNER_TEMP/load
out=$RUNNER_TEMP/evidence
mkdir "$root"

archive() {
    git archive "$1" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$2"
}

if [[ ${1:-} == reuse ]]; then
    git merge-base --is-ancestor "$revision" HEAD
else
    revision=$(git rev-parse HEAD)
    bash experiments/stage187/gm/package.sh "$DATA_ROOT" --sampled | tee "$out/sampled.json"
fi
if [[ ${1:-} == probe ]]; then
    # Observe private methods only inside an isolated baseline archive.
    archive "$base" "$root"
    cat experiments/stage197/load/probe.rs >> "$root/src/fabric/data.rs"
    echo 'fn main() { xumi::fabric::Device::load_probe() }' > "$root/examples/load_probe.rs"
    (
        cd "$root"
        cargo build --release --locked --target-dir target --example load_probe
    )
    python3 -B -m experiments.stage197.load.probe "$root/target/release/examples/load_probe" \
        "$DATA_ROOT" "$out/probe.jsonl"
    exit
fi

git diff --exit-code "$base" "$revision" -- Cargo.lock Cargo.toml
for role in baseline candidate; do
    ref=$base
    if [[ $role == candidate ]]; then ref=$revision; fi
    dir=$root/$role
    mkdir "$dir"
    archive "$ref" "$dir"
    if [[ ${1:-} == reuse ]]; then
        cp experiments/stage197/load/reuse.rs "$dir/examples/load_reuse.rs"
        build=(--example load_reuse)
    else
        build=(--bin xumi)
    fi
    (
        cd "$dir"
        cargo build --release --locked --target-dir target "${build[@]}"
        printf '%s\n' "$ref" > revision
    )
done
if [[ ${1:-} == reuse ]]; then
    python3 -B -m experiments.stage197.load.probe "$root/baseline/target/release/examples/load_reuse" \
        "$DATA_ROOT" "$out/reuse.jsonl" "$root/candidate/target/release/examples/load_reuse"
else
    python3 -B -m experiments.stage197.load "$root" "$DATA_ROOT" "$out/load"
fi
