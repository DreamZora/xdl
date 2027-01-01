#!/usr/bin/env bash
# Follow the original four-part run on the same worker, without changing its
# benchmark binaries, probe or results.
set -euo pipefail
base=30ade7c0e9d169740f7ffd2a351a1bdc91e5180bd12745a6abd496e681257173
root=$RUNNER_TEMP/pir186
revision=$(git rev-parse HEAD)
git merge-base --is-ancestor "$base" "$revision"
git diff --exit-code "$base" "$revision" -- Cargo.toml Cargo.lock
test "$(cat "$root/candidate/revision")" = "$revision"
mkdir "$root/unpacked"
git archive "$base" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$root/unpacked"
printf '%s\n' "$base" > "$root/unpacked/revision"
for role in unpacked candidate; do
    git show "$revision:experiments/stage186/packed/probe.rs" > "$root/$role/examples/pir_transfer.rs"
    (
        cd "$root/$role"
        if [[ $role == unpacked ]]; then
            cargo build --locked --release --target-dir target --bin xumi
        fi
        cargo build --locked --release --target-dir target --example pir_transfer
    )
done

python3 -B -m experiments.stage186.packed "$root" "$DATA_ROOT" "$RUNNER_TEMP/evidence" "$FAMILY"
