#!/usr/bin/env bash
# Host-side tests. Pass the unpacked program, never a command that builds it.
set -euo pipefail
x=$(realpath "${1:?usage: recheck.sh KIT/xumi GROUP OUT}")
group=${2:?choose a group from README.md}
out=${3:?use a fresh results directory}
mkdir "$out"
out=$(realpath "$out")
export PYTHONDONTWRITEBYTECODE=1 XUMI_COMPILER="$x" XUMI="$x" XUMI_EDITOR_COMPILER="$x"
check() {
    local name=$1
    shift
    echo "$group: $name"
    "$@" >"$out/$name.log" 2>&1 || {
        tail -30 "$out/$name.log" >&2
        return 1
    }
}
run() {
    local name=$1
    shift
    check "$name" python3 -m "experiments.stage$name" "$x" "$@"
}
case "$group" in
    stream)
        run 126 --library-root stdlib
        run 126.audio --library-root stdlib
        run 126.imaging
        run 126.standalone --library-root stdlib
        run 126wiring --hardware
        ;;
    sources)
        check vendor python3 -m unittest experiments.stage126vendor.test_vendor
        run 131project.accept
        check editor bash experiments/stage136editor/recheck.sh "$x"
        ;;
    data)
        run 130records
        run 131regmap
        run 131generation
        run 131types
        check tables python3 -m experiments.stage131lists --compiler "$x"
        run 131hold
        ;;
    storage)
        run 130
        run 130.public
        run 130hold --verify
        run 132
        run 132.scalar
        run 132.hold
        run 132.ownership
        check acquisition python3 -m experiments.stage132.device --compiler "$x" --out "$out/acquisition"
        check banking python3 -m experiments.stage132.physical --compiler "$x" --out "$out/banking"
        ;;
    behavior)
        run 127
        run 127hold
        run 128.public.check
        run 128.held.check
        check trace sh experiments/stage128trace/recheck.sh "$x"
        run 128trace.compare
        ;;
    resources)
        run 129tools.ranges
        run 129tools.process "$(command -v yosys)" "$(command -v iverilog)" "$(command -v vvp)"
        run 129.check "$(command -v yosys)"
        ;;
    ip)
        run 133packages "$(command -v iverilog)" "$(command -v vvp)"
        run 133bind "$(command -v iverilog)" "$(command -v vvp)"
        run 133
        check binding python3 experiments/stage133/hold/check.py "$x"
        ;;
    proofs)
        run 134contracts.isolated
        run 134properties.isolated --yosys "$(command -v yosys)" \
            --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
        check ordered python3 experiments/stage134properties/hold/check.py "$x" "$(command -v yosys)"
        run 134equiv --yosys "$(command -v yosys)"
        run 134equiv.trials.compare
        ;;
    physical)
        check placement python3 -m experiments.stage135.recheck --compiler "$x" \
            --tools "${XUMI_PHYSICAL_TOOLS:?supply a toolchain TOML}" \
            --chipdb "$XUMI_ICE_ROOT/share/nextpnr" --out "$out/placement"
        check joint python3 -m experiments.through136.compare "$x" "$XUMI_PHYSICAL_TOOLS" "$XUMI_ICE_ROOT/share/nextpnr"
        check recorder python3 -m experiments.stage136 "$out/recorder" --compiler "$x" --language xumi
        check framed python3 -m experiments.stage136.framed "$out/framed" --compiler "$x"
        ;;
    devices)
        check mapping bash experiments/stage135mapping/check.sh "$x" "$(command -v yosys)" \
            "$(command -v yosys-abc)" "$(command -v iverilog)" "$(command -v vvp)" "$XUMI_ICE_ROOT/share/yosys"
        check replay bash experiments/stage135replay/check.sh "$x" "$(command -v yosys)" \
            "$(command -v iverilog)" "$(command -v vvp)"
        check timing bash experiments/stage135timing/recheck.sh "$x"
        check packages python3 -m experiments.stage135packages.isolate --exe "$x" \
            --ice-root "$XUMI_ICE_ROOT" --eda-root "$EDA_ROOT" --nextpnr "$NEXTPNR" \
            --icestorm "$ICESTORM" --liberty "$XUMI_LIBERTY"
        ;;
    coverage)
        check coverage bash experiments/stage135timing/coverage/audit.sh "$x" \
            "${XUMI_COVERAGE_INPUTS:?supply the four routed coverage cases}"
        ;;
    static)
        check catalog sh experiments/stage125/standalone.sh "$x"
        run 126.standalone --library-root stdlib --static-orc
        run 126hold.standalone
        run 131project.accept --static
        run 134properties.isolated --orc --yosys "$(command -v yosys)" \
            --iverilog "$(command -v iverilog)" --vvp "$(command -v vvp)"
        ;;
    *) echo "unknown group: $group" >&2; exit 2 ;;
esac
echo "$group: passed"
