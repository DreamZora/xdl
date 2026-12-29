#!/bin/sh
# Run from the repository root. Only this step needs Maven Central.
set -eu
dir=target/stage94/chisel
mkdir -p "$dir/lib" "$dir/bin"
fetch() {
    curl -fsSL --retry 2 "https://repo.maven.apache.org/maven2/$1" -o "$2.part"
    mv "$2.part" "$2"
}
while read -r path; do
    fetch "$path" "$dir/lib/${path##*/}"
done < experiments/stage94/chisel/maven.txt
fetch org/chipsalliance/llvm-firtool/1.162.0/llvm-firtool-1.162.0-linux-x64.jar "$dir/firtool.jar"
cd "$dir"
exe=org.chipsalliance/llvm-firtool/linux-x64/bin/firtool
jar xf firtool.jar "$exe"
mv "$exe" bin/firtool
chmod +x bin/firtool
bin/firtool --version
