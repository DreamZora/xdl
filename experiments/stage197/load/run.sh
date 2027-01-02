#!/usr/bin/env bash
set -euo pipefail
case ${1:-} in
    '') base=5a77f29007d5d8c472da13b7dacfd0e20d14c4101a17b7fd9ac5caad5b3f0b6e ;;
    probe) base=9db860b7c9559f03eecd5a0a1e846dcead946b1da08564731f61d3f5d81e121d ;;
    *) echo 'Usage: run.sh [probe]' >&2; exit 2 ;;
esac
git merge-base --is-ancestor "$base" HEAD
root=$RUNNER_TEMP/load
out=$RUNNER_TEMP/evidence
mkdir "$root"
bash experiments/stage187/gm/package.sh "$DATA_ROOT" --sampled | tee "$out/sampled.json"

archive() {
    git archive "$1" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$2"
}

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

git diff --exit-code "$base" HEAD -- Cargo.lock Cargo.toml
revision=$(git rev-parse HEAD)
for role in baseline candidate; do
    ref=$base
    if [[ $role == candidate ]]; then ref=$revision; fi
    dir=$root/$role
    mkdir "$dir"
    archive "$ref" "$dir"
    (
        cd "$dir"
        cargo build --release --locked --target-dir target --bin xumi
        printf '%s\n' "$ref" > revision
    )
done
python3 -B -m experiments.stage197.load "$root" "$DATA_ROOT" "$out/load"

# Observe both public readers outside the timed, uninstrumented CLI runs.
for role in baseline candidate; do
    dir=$root/$role
    cp experiments/stage197/load/reuse.rs "$dir/examples/load_reuse.rs"
    (
        cd "$dir"
        cargo build --release --locked --target-dir target --example load_reuse
    )
done
python3 -B -m experiments.stage197.load.probe "$root/baseline/target/release/examples/load_reuse" \
    "$DATA_ROOT" "$out/load/reuse.jsonl" "$root/candidate/target/release/examples/load_reuse"
