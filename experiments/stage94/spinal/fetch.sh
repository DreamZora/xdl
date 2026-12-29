#!/bin/sh
# From the repository root. Only this step needs Maven Central.
set -eu
cache=target/stage94/spinal/jars
mkdir -p "$cache"
fetch() {
    jar=$2-$3.jar
    curl -fsSL --retry 2 -o "$cache/$jar.part" "https://repo.maven.apache.org/maven2/$1/$2/$3/$jar"
    mv "$cache/$jar.part" "$cache/$jar"
}
for module in core idsl-plugin idsl-payload sim lib; do
    fetch com/github/spinalhdl "spinalhdl-${module}_2.13" 1.15.1
done
for module in compiler library reflect; do
    fetch org/scala-lang "scala-$module" 2.13.12
done
fetch io/github/java-diff-utils java-diff-utils 4.12
fetch org/jline jline 3.22.0
fetch org/scalactic scalactic_2.13 3.2.10
fetch com/github/scopt scopt_2.13 4.1.0
fetch com/lihaoyi sourcecode_2.13 0.3.0
fetch commons-io commons-io 2.11.0
fetch net/openhft affinity 3.23.2
fetch org/slf4j slf4j-simple 2.0.5
fetch org/slf4j slf4j-api 2.0.5
fetch com/github/oshi oshi-core 6.4.0
fetch net/java/dev/jna jna 5.13.0
fetch net/java/dev/jna jna-platform 5.12.1
