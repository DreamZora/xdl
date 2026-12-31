#!/bin/sh
# Build both CLIs and their uninstrumented probes from the same checkout.
set -eu
revision=$(git rev-parse --verify --end-of-options "${1:?usage: build.sh revision new-output-directory}^{commit}")
out=${2:?usage: build.sh revision new-output-directory}
mkdir -p "$(dirname "$out")"
mkdir "$out"
git archive -o "$out/source.tar" "$revision" Cargo.toml Cargo.lock build.rs src examples
tar -xf "$out/source.tar" -C "$out"
cp experiments/stage111/kernel/kernel.rs "$out/examples/"
printf '%s\n' "$revision" > "$out/revision"
export LLVM_CONFIG=${LLVM_CONFIG:-llvm-config-21}

build() {
    name=$1
    shift
    cargo build -j2 --locked --offline --release --manifest-path "$out/Cargo.toml" \
        --target-dir "$out/target" --bin xumi --example kernel "$@"
    mkdir "$out/$name"
    cp "$out/target/release/xumi" "$out/target/release/examples/kernel" "$out/$name/"
}

build plain
build jit --features llvm-orc
