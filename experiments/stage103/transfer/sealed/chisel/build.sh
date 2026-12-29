set -eu
lib="$TOOLS/chisel/lib"
java -XX:ActiveProcessorCount=2 -cp "$lib/*" scala.tools.nsc.Main \
  -cp "$lib/*" -Xplugin:"$lib/chisel-plugin_2.13.18-7.17.0.jar" \
  -deprecation -d "$1" Trial.scala Generate.scala
java -XX:ActiveProcessorCount=2 -cp "$1:$lib/*" Generate "$1"
"$TOOLS/chisel/bin/firtool" "$1/Trial.fir" --num-threads=2 --disable-all-randomization \
  --default-layer-specialization=disable \
  --lowering-options=disallowPackedArrays,disallowLocalVariables -o "$1/Trial.sv"
