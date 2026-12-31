#!/bin/sh
# Use the unpacked compilers. Host checks also load circuit fixtures and EDA tools.
set -eu
d=${1:?default kit directory}
j=${2:?static ORC kit directory}
out=${3:?fresh report directory}
mkdir "$out"
x=$d/xumi
jit=$j/xumi
check() {
    name=$1
    shift
    echo "$name"
    "$@" >"$out/$name.log"
}
run() {
    suite=$1
    shift
    check "$suite" python3 -m "experiments.$suite" "$@"
}
case ${4:-all} in
    memory|language|library|orc|meter) group=$4 ;;
    all) group=all ;;
    *) echo 'expected memory, language, library, orc, meter or all' >&2; exit 2 ;;
esac
if [ "$group" = all ] || [ "$group" = memory ]; then
    run stage132.contract "$x"
    run stage132.inventory "$x"
    run stage132.score "$x"
    run stage138.public --compiler "$x"
    check device bash experiments/stage138/device/check.sh "$x" "$(command -v yosys)" \
        "$(command -v yosys-abc)" "$(command -v iverilog)" "$(command -v vvp)" \
        "${XUMI_ICE_ROOT:-/usr}/share/yosys"
    run stage138macro "$x"
fi
if [ "$group" = all ] || [ "$group" = language ]; then
    run stage137values.telemetry "$x"
    run stage137values.decoder "$x"
    run stage137valuehold "$x" --verify
    run stage137cdc "$x"
    run stage137cdchold "$x" "$out/lookup.json"
    run stage139functions "$x"
    run stage139fnhold "$x"
    run stage139collections --compiler "$x"
    run stage139listhold "$x"
fi
if [ "$group" = all ] || [ "$group" = library ]; then
    run stage140math "$x" --library-root "$d/stdlib"
    run stage140mathhold "$x" --std-root "$d/stdlib"
    run stage140stream "$x" --library-root "$d/stdlib"
    run stage140streamhold "$x" --std "$d/stdlib"
fi
if [ "$group" = all ] || [ "$group" = orc ]; then
    check math-orc python3 -m experiments.stage140math "$jit" --library-root "$j/stdlib" --static-orc
    run stage141ram "$jit" --static-orc
    run stage141events "$jit"
    run stage141hold "$jit"
    run stage126hold.standalone "$jit"
fi
if [ "$group" = all ] || [ "$group" = meter ]; then
    run through142.measurement "$x" --library "$d/stdlib"
    check meter-orc python3 -m experiments.through142.measurement "$jit" --library "$j/stdlib" --static-orc
fi
