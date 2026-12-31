#!/bin/sh
# Build inside the source/ directory of the Linux release materials archive.
set -eu
cd "$(dirname "$0")"
unset CARGO_ENCODED_RUSTFLAGS RUSTC_WORKSPACE_WRAPPER RUSTC_WRAPPER
export CARGO_TARGET_DIR="$PWD/target" CARGO_INCREMENTAL=0 CARGO_PROFILE_RELEASE_STRIP=symbols
export RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$PWD=. --remap-path-prefix=${RUSTUP_HOME:-$HOME/.rustup}=/rustup"
exec cargo --config .cargo/offline.toml build --frozen --release --bin xumi \
  --target x86_64-unknown-linux-gnu "$@"
