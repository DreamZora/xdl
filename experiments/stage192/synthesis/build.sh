#!/usr/bin/env bash
# Only revert the mode inventory in A/R, not other mapper or router changes.
set -euo pipefail
before=1858f8fb0585c917049c1a0b81d95765cfc5d3e8c119716c714949628a49cf6c
after=aab001129d1a0b0c10f0af9483f6cd085be34f7c0b68d808aff286ea74842cf3
revision=$(git rev-parse HEAD)
git merge-base --is-ancestor "$after" "$revision"
root=${1:?new build directory}
mkdir "$root"
for role in baseline candidate; do
    dir=$root/$role
    mkdir "$dir"
    git archive "$revision" Cargo.toml Cargo.lock LICENSE build.rs src examples | tar -x -C "$dir"
    if [[ $role == baseline ]]; then
        git diff "$before" "$after" -- src/fabric/synth.rs | (cd "$dir" && git apply --no-index -R)
    fi
    git show "$revision:experiments/stage192/synthesis/probe.rs" > "$dir/examples/synthesis_probe.rs"
    (
        cd "$dir"
        cargo build --locked --release --target-dir target --bin xumi --example synthesis_probe
        printf '%s\n' "$revision" "$role" > revision
    )
done
