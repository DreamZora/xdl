#!/bin/sh
# From the repository root. Keep alternate source trees and Cargo targets apart.
set -eu
mkdir -p target
dir=$(mktemp -d "$PWD/target/stage16.XXXXXXXX")
printf '%s\n' "$dir"
for id in base new; do
    tree=$dir/$id
    mkdir -p "$tree/tests"
    git archive f3d6050 Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$tree"
    # Frozen diagnostic probe as used in the archived samples.
    git show 2583e59:tests/hierarchy_perf.rs > "$tree/tests/hierarchy_perf.rs"
    if [ "$id" = new ]; then
        git archive 24321f7 src/sim.rs src/sim/hierarchy.rs src/sim/plan.rs | tar -x -C "$tree"
    fi
    (
        cd "$tree"
        export CARGO_TARGET_DIR="$tree/target"
        cargo build --locked --release --example profile_replay --bin xumi
        cargo test --locked --release --test hierarchy_perf
        cp target/release/xumi "$dir/$id-cli"
        cp target/release/deps/hierarchy_perf-???????????????? "$dir/$id-probe"
        if [ "$id" = new ]; then
            cargo build --locked --release --bin xumi --features llvm-orc
            cp target/release/xumi "$dir/orc"
        fi
    )
done
