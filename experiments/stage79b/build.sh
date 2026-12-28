#!/bin/sh
# Run from the repository root with a fresh destination.
set -eu
out=${1:?provide a new output directory}
mkdir "$out"
git clone --quiet --local --no-hardlinks --no-checkout . "$out/src"
patch="$PWD/experiments/stage79b/probe.patch"
cd "$out/src"
git checkout -q --detach 164811ae6cbbae742a95b306e83bb3e6a7b2fc3e6dee9e52eed8567b61d7bba7
unset CARGO_TARGET_DIR
cargo build --release --locked -j3 --bin xdl
cp target/release/xdl ../base
git apply "$patch"
cargo build --release --locked -j3 --bin xdl
cp target/release/xdl ../probe
sha256sum ../base ../probe "$patch"
