#!/bin/sh
# Run from the repository root with the stage94 Veryl 0.23.0 binary.
set -eu
tool=$PWD/target/stage94/veryl/bin/veryl
src=$(dirname "$0")
out=${1:?usage: build.sh OUT}
export RAYON_NUM_THREADS=2

build() {
    id=$1
    dir=$out/projects/$id
    mkdir -p "$dir"
    cp "$src/history.veryl" "$dir/$id.veryl"
    cat > "$dir/Veryl.toml" <<TOML
[project]
name = "$id"
version = "0.1.0"

[build]
omit_project_prefix = true
exclude_std = true

[properties]
W = $2
EXTRA = $3
TAG_MSB = $4
TOML
    (cd "$dir" && "$tool" build --out-dir ../..)
}

build base 8  0 true
build mix  13 2 false
build wide 65 1 true
build edge 1  0 false
