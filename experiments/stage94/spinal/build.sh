#!/bin/sh
set -eu
out=${1:?usage: build.sh OUT}
src=experiments/stage94/spinal
work=target/stage94/spinal
jars=$work/jars
plugin=$jars/spinalhdl-idsl-plugin_2.13-1.15.1.jar
if [ ! -f "$plugin" ]; then
    echo "Install dependencies first: sh $src/fetch.sh" >&2
    exit 1
fi
mkdir -p "$out"
classes=$(mktemp -d "$work/classes.XXXXXXXX")
trap 'rm -rf "$classes"' EXIT
java -XX:ActiveProcessorCount=2 -cp "$jars/*" scala.tools.nsc.Main \
    -usejavacp -Xplugin:"$plugin" -Xplugin-require:idsl-plugin -d "$classes" "$src"/*.scala
java -XX:ActiveProcessorCount=2 -cp "$classes:$jars/*" Generate "$out"
