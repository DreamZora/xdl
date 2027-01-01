#!/usr/bin/env bash
# Build single-file ablations after the four-device benchmark.
set -euo pipefail
root=${1:?stage186 build directory}
test "$(cat "$root/candidate/revision")" = "$(git rev-parse HEAD)"
probe() {
    (cd "$1"; cargo rustc --locked --release --target-dir target --example "$2" -- \
        --check-cfg 'cfg(indexed)' --cfg indexed)
}
restore() {
    local d=$root/$1 base=$2 file=$3
    git merge-base --is-ancestor "$base" HEAD
    mkdir "$d"
    git archive HEAD Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$d"
    git show "$base:$file" > "$d/$file"
    cp "$root/candidate/examples/fabric_measure.rs" "$d/examples/"
    printf '%s\n' "$base" > "$d/revision"
    probe "$d" fabric_measure
}

restore flat 057a3677f440d4a3563f671aa7197a4612fabc7bb10aa17bd596bc7df9148699 src/fabric/pnr.rs
python3 -B -m experiments.stage186.recheck "$root" "$DATA_ROOT" "$RUNNER_TEMP/evidence" "$FAMILY" flat

if [[ $FAMILY != gatemate ]]; then exit; fi
restore byte 886fe7ae3b1f9ba6461f7eb28bc8c265e23ca308668a1f4e585f70c8373cbd0f src/fabric/configure.rs
for arm in byte candidate; do
    src="$root/$arm/examples"
    sed -e '/let check = Instant::now();/i\    observe::ENABLED.store(true, std::sync::atomic::Ordering::Relaxed);' \
        -e '/let configure_ns = check.elapsed()/a\    observe::ENABLED.store(false, std::sync::atomic::Ordering::Relaxed);' \
        -e '/^    Ok(())/i\    observe::report();' "$src/fabric_measure.rs" > "$src/observe.rs"
    cat experiments/stage186/recheck/alloc.rs >> "$src/observe.rs"
    probe "$root/$arm" observe
done
python3 -B -m experiments.stage186.recheck "$root" "$DATA_ROOT" "$RUNNER_TEMP/evidence" "$FAMILY" byte
