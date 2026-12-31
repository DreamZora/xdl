#!/bin/sh
# Run from the repository root. The first line is the output directory.
set -eu
mkdir -p target
p=$(mktemp -d "$PWD/target/stage23.XXXXXXXX")
printf '%s\n' "$p"
for name in base new; do
    mkdir -p "$p/$name"
    git archive fe1fd44 Cargo.toml Cargo.lock build.rs src examples tests/hierarchy_perf.rs | tar -x -C "$p/$name"
    if [ "$name" = new ]; then
        git archive 6813999 src/sim/hierarchy.rs | tar -x -C "$p/$name"
    fi
    (
        cd "$p/$name"
        export CARGO_TARGET_DIR="$PWD/target"
        cargo test --locked --release --test hierarchy_perf
        cp target/release/xumi "$p/$name-cli"
        cp target/release/deps/hierarchy_perf-???????????????? "$p/$name-probe"
        if [ "$name" = new ]; then
            cargo build --locked --release --features llvm-orc --bin xumi
            cp target/release/xumi "$p/orc"
        fi
    )
done
