#!/usr/bin/env bash
# Use a disposable archive to measure the baseline's private methods.
set -euo pipefail
base=9db860b7c9559f03eecd5a0a1e846dcead946b1da08564731f61d3f5d81e121d
git merge-base --is-ancestor "$base" HEAD
root=$RUNNER_TEMP/load
out=$RUNNER_TEMP/evidence
mkdir "$root"
bash experiments/stage187/gm/package.sh "$DATA_ROOT" --sampled | tee "$out/sampled.json"
git archive "$base" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$root"
cat experiments/stage197/load/probe.rs >> "$root/src/fabric/data.rs"
echo 'fn main() { xumi::fabric::Device::load_probe() }' > "$root/examples/load_probe.rs"
(
    cd "$root"
    cargo build --release --locked --target-dir target --example load_probe
)
python3 -B -m experiments.stage197.load.probe "$root/target/release/examples/load_probe" \
    "$DATA_ROOT" "$out/probe.jsonl"
