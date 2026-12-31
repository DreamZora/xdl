#!/usr/bin/env bash
# Host drives independent checks; only the explicitly selected executables and
# their runtime files are available to the mapping and route commands.
set -euo pipefail
xumi=$(realpath "${1:?pass xumi}")
pnr=$(realpath "${2:?pass nextpnr-ice40 built with the combinational DSP model}")
src=${3:-experiments/stage153/banks}
d=experiments/stage154/banks
ice=${XUMI_ICE_ROOT:-/usr}
share=$ice/share/yosys
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$src"/{correlator,mac,bank}.xum "$src/device.jsonl" "$d"/{up5k.toml,bench.v,replay.json} \
    extensions/ice40/telemetry_native/dsp_pins.v "$work/"
python3 -m experiments.stage154.banks.check fixtures "$work"
abc=$(command -v yosys-abc)
source experiments/stage135replay/isolate.sh "$xumi" "$(command -v yosys)" "$(command -v iverilog)" "$(command -v vvp)"
add_runtime "$abc" "$pnr"
box=("${BWRAP[@]}" --ro-bind "$abc" /usr/bin/yosys-abc --ro-bind "$pnr" /usr/bin/nextpnr
     --ro-bind "$ice/share/nextpnr/ice40" "$ice/share/nextpnr/ice40"
     --bind "$work" /project --chdir /project)
for item in "$share"/*.v "$share"/ice40/*.{v,txt}; do
    box+=(--ro-bind "$item" "/usr/share/yosys/${item#"$share"/}")
done
libs=$(ldd "$pnr" | awk '$3~/^\//{print $3}' | xargs -n1 dirname | sort -u | paste -sd:)
box+=(--setenv LD_LIBRARY_PATH "$libs")
dut=(correlator.xum --lib bank.xum --lib mac.xum -P N=2 -P D=256 -P S=1)
tools=(--vectors events.jsonl --yosys /usr/bin/yosys --model-root /usr/share/yosys/ice40
       --iverilog /usr/bin/iverilog --vvp /usr/bin/vvp)
"${box[@]}" /xumi "${dut[@]}" --sim device.jsonl | tail -1 | jq -e '.checked==614'
map=("${box[@]}" /xumi mapping "${dut[@]}" --target up5k.toml --require ram --require product
     --abc /usr/bin/yosys-abc --replay replay.json "${tools[@]}" --out mapped)
"${map[@]}" | jq -e '.status=="mapped" and .functional_replay=="passed" and .replay.checked==1227
     and .replay.pins.status=="passed" and .replay.pins.checked==22'
python3 -m experiments.stage154.banks.check mapped "$work"

# Reverse the coefficient operands in the two actual SB_MAC16 instances.
status=0
"${box[@]}" /xumi replay replay.json --netlist swapped.json "${tools[@]}" >"$work/failed" || status=$?
test "$status" -eq 1
jq -e '.pins.status=="passed" and .first=={actual:"111000010000",event:1030,
       expected:"101110101001",port:"total"} and .mismatches==195' "$work/failed"
"${map[@]}" --check >"$work/rebuilt"
cmp "$work/mapped/report.json" "$work/rebuilt"

simulate() {
    "${box[@]}" /usr/bin/iverilog -g2005 -DNO_ICE40_DEFAULT_ASSIGNMENTS -s bench \
        -o sim bench.v "$@" /usr/share/yosys/ice40/cells_sim.v
    "${box[@]}" /usr/bin/vvp -N sim | tee "$work/sim.log"
    grep -Fq 'PASS 614 samples' "$work/sim.log"
}
simulate -DMAPPED mapped/mapped.v
grep -Fq 'writes=544 products=156' "$work/sim.log"
"${box[@]}" /usr/bin/nextpnr --up5k --package sg48 --freq 20 --seed 41 \
    --json mapped/mapped.json --asc route.asc --write routed.json --report timing.json \
    --sdf timing.sdf --detailed-timing-report --quiet
python3 -m experiments.stage154.banks.check route "$work"
"${box[@]}" /usr/bin/yosys -qp 'read_json model.json; rename top correlator; write_verilog -noattr routed.v'
simulate routed.v dsp_pins.v
