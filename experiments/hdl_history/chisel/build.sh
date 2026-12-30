#!/bin/sh
set -eu
out=${1:?supply output directory}
src=$(dirname "$0")
dir=target/stage94/chisel
mkdir -p "$out"
work=$(mktemp -d "$out/.chisel.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
java -XX:ActiveProcessorCount=2 -cp "$dir/lib/*" scala.tools.nsc.Main \
    -cp "$dir/lib/*" -Xplugin:"$dir/lib/chisel-plugin_2.13.18-7.17.0.jar" \
    -deprecation -d "$work" "$src"/Trial.scala "$src"/Emit.scala
java -XX:ActiveProcessorCount=2 -cp "$work:$dir/lib/*" Emit "$work"
for fir in "$work"/*.fir; do
    id=$(basename "$fir" .fir)
    "$dir/bin/firtool" "$fir" --num-threads=2 --disable-all-randomization \
        --default-layer-specialization=disable \
        --lowering-options=disallowPackedArrays,disallowLocalVariables \
        -o "$out/$id.sv"
done
