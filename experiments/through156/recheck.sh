#!/bin/sh
# Host drives isolated commands using the same two unpacked programs.
set -eu
x=$(realpath "${1:?default kit}/xumi")
kit=$(realpath "${2:?static kit}")
jit=$kit/xumi
lib=$kit/stdlib
out=${3:?new output directory}
group=${4:?language, simulation, library, storage, system, physical or delivery}
mkdir "$out"

check() {
    name=$1
    shift
    echo "$name"
    "$@" >"$out/$name.log"
}
run() {
    suite=$1
    shift
    check "$suite" python3 -B -m "experiments.stage$suite" "$@"
}
case "$group" in
    language)
        run 144.baseline "$jit"
        check collected python3 -B -m experiments.stage144.baseline "$jit" --source experiments/stage144/collected.xum
        run 144public "$jit"
        run 144hold "$jit" --static-orc
        run 145.public "$jit" --jit
        run 145hold "$jit" --engine orc
        ;;
    simulation)
        run 146 "$jit" --jit --hardware
        run 146hold "$jit" --orc
        run 147edit "$jit" --orc
        run 147jit "$jit"
        run 143memory "$jit" --static-orc --simulation-only
        run 143compute "$jit" --jit
        ;;
    library)
        run 148arb "$jit" --static-orc --library-root "$lib" --simulation-only
        run 148arbhold "$jit" --std "$lib" --static-orc --simulation-only
        check join python3 -B experiments/stage148arbhold/buffered/check.py "$x" "$jit" --std --library-root "$lib"
        run 148credit "$jit" --static-orc --library-root "$lib"
        run 148credithold "$x" --jit "$jit" --std "$lib" --simulation-only
        run 148flow "$jit" --static-orc --library-root "$lib" --simulation-only
        run 148flow.unknown "$jit" --library-root "$lib"
        run 148flowhold "$jit" --static-orc --library-root "$lib" --simulation-only
        run 148queue "$jit" --static-orc --library-root "$lib"
        run 148queuehold "$jit" --orc --std "$lib"
        ;;
    storage)
        run 149 "$jit" --static-orc
        run 149.layouts "$jit" --static-orc
        run 150 "$jit" --library-root "$lib" --static-orc
        run 150.physical "$x" --library-root "$lib" --jit "$jit"
        run 152 "$jit" --static-orc
        run 152.combined "$x"
        ;;
    system)
        for suite in fabric burst bridge; do
            run "151.$suite" "$x" --jit "$jit" --simulation-only
        done
        run 151.tap "$x" --jit "$jit" --std "$lib" --simulation-only
        run 153 "$jit" --static
        for suite in control banks stream; do
            run "153.$suite" "$jit" --jit --hardware
        done
        ;;
    physical)
        pnr=$(realpath "${5:?nextpnr-ice40 with DSP support}")
        run 148queue.device "$x" --library-root "$lib" --format rtlil
        run 149.macro "$jit"
        run 154.check "$jit" "$pnr" "${XUMI_ICE_ROOT:?iCE40 tool prefix}" --static-orc
        check banks bash experiments/stage154/banks/recheck.sh "$x" "$pnr"
        check sta bash experiments/stage154/sta/recheck.sh "$x" "$jit"
        ;;
    delivery)
        run 155 "$jit" --static
        run 156 "$jit" --static-orc
        run 156hold "$jit" --orc
        for suite in 146 146hold 147edit 149 152 153 155 156; do
            check "$suite-default" python3 -B -m "experiments.stage$suite" "$x"
        done
        check wiring-default python3 -B -m experiments.stage150 "$x" --library-root "$(dirname "$x")/stdlib"
        ;;
    *) echo "Unknown group: $group" >&2; exit 2 ;;
esac
