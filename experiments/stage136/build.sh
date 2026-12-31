#!/bin/sh
# Run in the repository root: build.sh LANGUAGE SOURCE_DIRECTORY OUT
set -eu
lang=$1
src=$2
out=$3
tools=${TOOLS94:-$PWD/target/stage94}/$lang
mkdir -p "$out"
case "$lang" in
    chisel)
        mkdir -p "$out/classes"
        java -XX:ActiveProcessorCount=2 -cp "$tools/lib/*" scala.tools.nsc.Main \
            -cp "$tools/lib/*" -Xplugin:"$tools/lib/chisel-plugin_2.13.18-7.17.0.jar" \
            -deprecation -d "$out/classes" "$src"/*.scala
        java -XX:ActiveProcessorCount=2 -cp "$out/classes:$tools/lib/*" Emit "$out"
        "$tools/bin/firtool" "$out/Trial.fir" --num-threads=2 --disable-all-randomization \
            --default-layer-specialization=disable \
            --lowering-options=disallowPackedArrays,disallowLocalVariables -o "$out/Trial.sv"
        ;;
    spinal)
        mkdir -p "$out/classes"
        java -XX:ActiveProcessorCount=2 -cp "$tools/jars/*" scala.tools.nsc.Main \
            -usejavacp -Xplugin:"$tools/jars/spinalhdl-idsl-plugin_2.13-1.15.1.jar" \
            -Xplugin-require:idsl-plugin -d "$out/classes" "$src"/*.scala
        java -XX:ActiveProcessorCount=2 -cp "$out/classes:$tools/jars/*" Generate "$out"
        ;;
    veryl)
        mkdir -p "$out/project"
        cp "$src/Trial.veryl" "$out/project/"
        cat > "$out/project/Veryl.toml" <<'TOML'
[project]
name = "capture"
version = "0.1.0"

[build]
omit_project_prefix = true
exclude_std = true
TOML
        (cd "$out/project" && RAYON_NUM_THREADS=2 "$tools/bin/veryl" build --out-dir ..)
        ;;
    xumi)
        set -- "$src/Trial.xum"
        for lib in "$src"/*.xum; do
            if [ "$lib" != "$src/Trial.xum" ]; then set -- "$@" --lib "$lib"; fi
        done
        "${XUMI136:?set XUMI136 to xumi}" "$@" --emit sv -o "$out/Trial.sv"
        ;;
    *) echo "Unsupported language: $lang" >&2; exit 2;;
esac
