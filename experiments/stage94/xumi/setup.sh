#!/usr/bin/env bash
# Run from the repository root, with the locked Cargo dependencies cached.
set -eo pipefail
rev=728c782bea974c463f9dd6f922331a5426446f8a19ad6d04d7c2524ed38f575f
base=target/stage94/xumi
mkdir -p "$base"
git archive "$rev" Cargo.toml Cargo.lock build.rs src RIGHTS.md stdlib examples \
    experiments/stage75/Slot.xdl experiments/stage91/widths | tar -x -C "$base"

cd "$base"
rustc --version
cargo --version
cargo build --locked --release --offline --bin xdl -j2 --target-dir target
xdl=target/release/xdl
"$xdl" examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl
"$xdl" examples/std/Quantize.xdl --library-root stdlib --sim examples/std/Quantize.jsonl
"$xdl" experiments/stage75/Slot.xdl --library-root stdlib --emit signature >slot.json
