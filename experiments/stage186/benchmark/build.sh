#!/usr/bin/env bash
# Run from the repository root on an Actions runner with both commits.
set -euo pipefail
base=f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c
candidate=$(git rev-parse HEAD)
root=${1:?new build directory}
mkdir "$root"
git diff --exit-code "$base" "$candidate" -- Cargo.lock
for role in baseline candidate; do
    rev=$base
    cfg=()
    if [[ $role == candidate ]]; then
        rev=$candidate
        cfg=(--cfg indexed)
    fi
    dir=$root/$role
    mkdir "$dir"
    git archive "$rev" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$dir"
    git show "$candidate:experiments/stage186/benchmark/fabric_measure.rs" > "$dir/examples/fabric_measure.rs"
    (
        cd "$dir"
        cargo build --locked --release --target-dir target --bin xumi
        cargo rustc --locked --release --target-dir target --example fabric_measure -- \
            --check-cfg 'cfg(indexed)' "${cfg[@]}"
        echo "$rev" > revision
    )
done
