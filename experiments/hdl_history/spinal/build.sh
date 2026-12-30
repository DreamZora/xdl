#!/bin/sh
set -eu
out=${1:?usage: build.sh OUT}
src=$(dirname "$0")
jars=target/stage94/spinal/jars
plugin=$jars/spinalhdl-idsl-plugin_2.13-1.15.1.jar
if [ ! -f "$plugin" ]; then
    echo "Missing SpinalHDL 1.15.1 dependencies in $jars" >&2
    exit 1
fi
mkdir -p "$out"
classes=$(mktemp -d "$out/classes.XXXXXXXX")
trap 'rm -rf "$classes"' EXIT
java -XX:ActiveProcessorCount=2 -cp "$jars/*" scala.tools.nsc.Main \
    -usejavacp -Xplugin:"$plugin" -Xplugin-require:idsl-plugin -d "$classes" "$src/Trial.scala"
java -XX:ActiveProcessorCount=2 -cp "$classes:$jars/*" Generate "$out"
