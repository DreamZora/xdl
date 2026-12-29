#!/bin/sh
# Run from the repository root with the Chisel toolchain installed and Verilator on PATH.
set -eu
src=experiments/stage94/chisel
dir=target/stage94/chisel
work=$(mktemp -d "$dir/chiselsim.XXXXXXXX")
echo "ChiselSim workspace: $work"
verilator --version
python3 -m experiments.stage94.chisel.native.vectors > "$work/vectors.json"
java -XX:ActiveProcessorCount=3 -cp "$dir/lib/*" scala.tools.nsc.Main \
    -cp "$dir/lib/*" -Xplugin:"$dir/lib/chisel-plugin_2.13.18-7.17.0.jar" \
    -deprecation -d "$work" "$src"/*.scala "$src/native/Replay.scala"
java -XX:ActiveProcessorCount=3 -cp "$work:$dir/lib/*" Replay "$work" "$PWD/$dir/bin/firtool"
