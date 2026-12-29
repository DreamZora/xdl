set -eu
lib="$TOOLS/spinal/jars"
java -XX:ActiveProcessorCount=2 -cp "$lib/*" scala.tools.nsc.Main \
  -usejavacp -Xplugin:"$lib/spinalhdl-idsl-plugin_2.13-1.15.1.jar" \
  -Xplugin-require:idsl-plugin -d "$1" Trial.scala Generate.scala
java -XX:ActiveProcessorCount=2 -cp "$1:$lib/*" Generate "$1"
