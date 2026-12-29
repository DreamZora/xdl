#!/bin/sh
# Run from the repository root. Each variant gets its own Veryl project.
set -eu
tool=$PWD/target/stage94/veryl/bin/veryl
src=$(dirname "$0")
out=${1:?usage: build.sh OUT}
export RAYON_NUM_THREADS=2

build() {
    id=$1
    shift
    dir=$out/projects/$id
    mkdir -p "$dir"
    cp "$src/${id%[0-9]}.veryl" "$dir/$id.veryl"
    cat > "$dir/Veryl.toml" <<TOML
[project]
name = "$id"
version = "0.1.0"

[build]
omit_project_prefix = true
exclude_std = true

[properties]
TOML
    printf '%s\n' "$@" >> "$dir/Veryl.toml"
    (cd "$dir" && "$tool" build --out-dir ../..)
}

build fifo0 W=8  D=2 REPLACE=false
build fifo1 W=17 D=3 REPLACE=false
build fifo2 W=17 D=3 REPLACE=true
build mac0 W=5 S=2 L=1
build mac1 W=9 S=4 L=2
build arb0 N=2
build arb1 N=5
build cdc
build array0 R=4 C=4
build array1 R=3 C=5
build bus0 B=32 N=2
build bus1 B=64 N=3
