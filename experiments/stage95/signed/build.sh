#!/usr/bin/env bash
# From the repository root. Apply only to the exact pre-experiment snapshot.
set -euo pipefail
base=cedfa97192b44812fbfd8c58e09d8d1f2e4d8d8af6ada52eae6ffea8eb23ec27
dest=target/stage95signed/probe
mkdir -p "$dest"
git archive "$base" Cargo.toml Cargo.lock build.rs src examples tests stdlib experiments/stage91 |
    tar -x -C "$dest"
patch --batch --fuzz=0 -d "$dest" -p1 <experiments/stage95/signed/sint.patch
cargo build --manifest-path "$dest/Cargo.toml" -j2 --locked --offline --release --bin xdl --target-dir "$dest/target"
