#!/usr/bin/env bash
# Private build roots keep the diagnostic probe separate from release binaries.
set -euo pipefail
out=${1:?supply a new build directory}
mkdir "$out"
for name in base solo merged phases; do
    dir="$out/$name"
    mkdir "$dir"
    revision=01bb0902
    if [[ "$name" == base || "$name" == solo ]]; then revision=728c782b; fi
    git archive "$revision" Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$dir"
    args=(--bin xdl)
    case $name in
    solo)
        git archive 01bb0902 src/rtl/mapping.rs src/session/v1.rs | tar -x -C "$dir"
        ;;
    merged)
        args+=(--example profile_replay --example measure_timing)
        ;;
    phases)
        echo 'pub use elab::build as stage100_elaborate;' >> "$dir/src/lib.rs"
        cp experiments/stage100/phases.rs "$dir/examples/stage100.rs"
        args=(--example stage100)
        ;;
    esac
    (cd "$dir"; cargo build -j2 --locked --offline --release "${args[@]}")
done
