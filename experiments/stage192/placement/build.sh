#!/usr/bin/env bash
# Two release builds of the same tree, differing only in the placer.
set -euo pipefail
base=31237d1289e5e0c9a443b91530cd53d6dff3112280bf362ce2bbdd0c0df186ed
revision=$(git rev-parse HEAD)
root=${1:?new build directory}
mkdir "$root"
for role in baseline candidate; do
    dir=$root/$role
    mkdir "$dir"
    git archive "$revision" Cargo.toml Cargo.lock LICENSE build.rs src examples \
        experiments/stage91/composition/fixture/blocks/demo/Stage.xum \
        experiments/stage91/types/Fold.xum | tar -x -C "$dir"
    placer=$revision
    if [[ $role == baseline ]]; then
        placer=$base
        git show "$base:src/fabric/pnr/place.rs" > "$dir/src/fabric/pnr/place.rs"
    fi
    git show "$revision:experiments/stage186/benchmark/fabric_measure.rs" > "$dir/examples/fabric_measure.rs"
    (
        cd "$dir"
        cargo build --locked --release --target-dir target --bin xumi
        cargo rustc --locked --release --target-dir target --example fabric_measure -- \
            --check-cfg 'cfg(indexed)' --cfg indexed
        if [[ $role == candidate ]]; then
            cargo test --locked --release --target-dir target --lib fabric::pnr::place::tests
        fi
        printf '%s\n' "$revision" "$placer" > revision
    )
done
