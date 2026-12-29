#!/bin/sh
set -eu
out=${1:?usage: sh experiments/stage94/xdl/build.sh OUT}
base=target/stage94/xdl
xdl=${XDL94:-$base/target/release/xdl}
mkdir -p "$out"
emit() {
    id=$1
    src=experiments/stage94/xdl/$2.xdl
    shift 2
    "$xdl" "$src" "$@" --library-root "$base/stdlib" --emit sv    -o "$out/$id.sv"
    "$xdl" "$src" "$@" --library-root "$base/stdlib" --emit v     -o "$out/$id.v"
    "$xdl" "$src" "$@" --library-root "$base/stdlib" --emit rtlil -o "$out/$id.il"
    "$xdl" "$src" "$@" --library-root "$base/stdlib" --emit gates -o "$out/$id.gates.il"
}
emit fifo0 fifo -P W=8  -P D=2 -P POLICY=1
emit fifo1 fifo -P W=17 -P D=3 -P POLICY=1
emit fifo2 fifo -P W=17 -P D=3 -P POLICY=2
emit mac0 mac -P W=5 -P S=2 -P L=1
emit mac1 mac -P W=9 -P S=4 -P L=2
emit arb0 arb -P N=2
emit arb1 arb -P N=5
emit cdc cdc
emit array0 array -P R=4 -P C=4
emit array1 array -P R=3 -P C=5
emit bus0 bus -P B=32 -P N=2
emit bus1 bus -P B=64 -P N=3
