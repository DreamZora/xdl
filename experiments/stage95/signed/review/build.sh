#!/usr/bin/env bash
# Rebuild separately. Keep the frozen probe executable for the pre/post check.
set -euo pipefail
dest=target/stage95signed/revised
src=experiments/stage95/signed
mkdir -p "$dest"
git archive cedfa971 Cargo.toml Cargo.lock build.rs src examples tests stdlib xdl_tools \
    experiments/stage91 experiments/range_checks experiments/stage47b experiments/stage50tools |
    tar -x -C "$dest"
for layer in sint tools review/revision; do
    patch --batch --fuzz=0 -d "$dest" -p1 <"$src/$layer.patch"
done
cargo build --manifest-path "$dest/Cargo.toml" --locked --offline --release --bin xdl -j2 --target-dir "$dest/target"
