#!/usr/bin/env bash
# Build the single-file ablation *after* the four-device benchmark.
set -euo pipefail
root=${1:?stage186 build directory}
base=886fe7ae3b1f9ba6461f7eb28bc8c265e23ca308668a1f4e585f70c8373cbd0f
git merge-base --is-ancestor "$base" HEAD
test "$(cat "$root/candidate/revision")" = "$(git rev-parse HEAD)"
d=$root/byte
mkdir "$d"
git archive HEAD Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$d"
git show "$base:src/fabric/configure.rs" > "$d/src/fabric/configure.rs"
cp "$root/candidate/examples/fabric_measure.rs" "$d/examples/"
printf '%s\n' "$base" > "$d/revision"
probe() {
    (cd "$1"; cargo rustc --locked --release --target-dir target --example "$2" -- \
        --check-cfg 'cfg(indexed)' --cfg indexed)
}
probe "$d" fabric_measure
for arm in byte candidate; do
    src="$root/$arm/examples"
    sed -e '/let check = Instant::now();/i\    observe::ENABLED.store(true, std::sync::atomic::Ordering::Relaxed);' \
        -e '/let configure_ns = check.elapsed()/a\    observe::ENABLED.store(false, std::sync::atomic::Ordering::Relaxed);' \
        -e '/^    Ok(())/i\    observe::report();' "$src/fabric_measure.rs" > "$src/observe.rs"
    cat experiments/stage186/recheck/alloc.rs >> "$src/observe.rs"
    probe "$root/$arm" observe
done
python3 -B -m experiments.stage186.recheck "$root" "$DATA_ROOT" "$RUNNER_TEMP/evidence"
