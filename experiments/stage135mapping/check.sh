#!/usr/bin/env bash
# Host-side acceptance only. Every tool sees just a temporary project, the
# requested executables and their runtime files, without a checkout or network.
set -euo pipefail
source experiments/stage135replay/isolate.sh "${1:?pass xumi}" "${2:?pass yosys}" "${4:?pass iverilog}" "${5:?pass vvp}"
abc=${3:?pass yosys-abc}
data=${6:?pass Yosys data directory}
add_runtime "$abc"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
src=experiments/stage135mapping
cp experiments/stage39b/Manual.xum experiments/stage36a/data.hex \
   experiments/stage52mapping/{up5k,hx1k}.toml experiments/stage51timing/Product.xum \
   "$src"/{ram.json,events.jsonl,probe.v} "$work"
box=("${BWRAP[@]}" --ro-bind "$abc" /usr/bin/yosys-abc --bind "$work" /project --chdir /project)
for support in "$data"/*.v "$data"/ice40/*.{v,txt}; do
    box+=(--ro-bind "$support" "/usr/share/yosys/${support#"$data"/}")
done
run=("${box[@]}" /xumi)
map=("${run[@]}" mapping --yosys /usr/bin/yosys --abc /usr/bin/yosys-abc)
ram=("${map[@]}" Manual.xum --image DATA=data.hex --target hx1k.toml --require ram)
replay=(--replay ram.json --vectors events.jsonl --model-root /usr/share/yosys/ice40
        --iverilog /usr/bin/iverilog --vvp /usr/bin/vvp)
reject() {
    local expected=$1 status=0
    shift
    "$@" > "$work/out" 2> "$work/error" || status=$?
    test "$status" = 1
    test ! -s "$work/out"
    grep -Fq "$expected" "$work/error"
}
"${run[@]}" Manual.xum --image DATA=data.hex --events events.jsonl |
    tail -n1 | jq -e '.checked==19 and .events==20 and .status=="ok"'
"${ram[@]}" --out plain | jq -e '.functional_replay=="not_run" and .cells.SB_RAM40_4K==1'
# The independent reviewer binds all three inputs, not just the contract.
digest() { sha256sum "$work/$1" | cut -d' ' -f1; }
printf '{"contract":"%s","vectors":"%s","netlist":"%s"}\n' \
    "$(digest ram.json)" "$(digest events.jsonl)" "$(digest plain/mapped.json)" > "$work/receipt.json"
delivery=("${ram[@]}" "${replay[@]}" --receipt receipt.json --out delivered)
"${delivery[@]}" > "$work/report"
jq -e '.status=="mapped" and .backend=="rtlil" and .timing=="not_run" and
    .functional_replay=="passed" and .replay.binding=="checked" and .replay.checked==19 and
    .replay.pins.status=="passed" and .replay.pins.checked==11 and
    .operations.ram[0].at.line==12 and .matches.ram["cells.0.0"].live_bits==16 and
    .cells=={"SB_DFF":24,"SB_DFFE":32,"SB_DFFESR":33,"SB_DFFSR":32,"SB_LUT4":120,"SB_RAM40_4K":1}
    and (.artifacts|length)==7 and (.dependencies|length)>0' "$work/report"
cmp "$work/report" "$work/delivered/report.json"
cmp "$work/plain/mapped.json" "$work/delivered/mapped.json"

# Observe the real write pins of the same delivered netlist. Convert pin order
# and active-low masks in the test monitor, not in the generic checker.
jq -r '.inputs | select(.clk==1) | [.rst,.re,.raddr,.we,.waddr,.wdata,.mask] | @tsv' \
    "$work/events.jsonl" > "$work/inputs.txt"
"${box[@]}" /usr/bin/iverilog -g2005 -o probe -s probe -DNO_ICE40_DEFAULT_ASSIGNMENTS \
    /usr/share/yosys/ice40/cells_sim.v delivered/mapped.v probe.v
"${box[@]}" /usr/bin/vvp probe > "$work/physical.json"
jq -s --slurpfile actual "$work/physical.json" '
    to_entries | map(select(.value.inputs.clk==1)) |
    {depth:256,width:16,latency:1,edges:map(.key+1),sampled_edges:map(.key+1),
     accepted:map((.key+1) as $n | .value.inputs | select(.we==1 and .rst==0) |
                  [$n,.waddr,.wdata,.mask]),observed:$actual[0]}' \
    "$work/events.jsonl" > "$work/writes.json"
"${run[@]}" replay writes writes.json | jq -e '
    .status=="matched" and .accepted==4 and .observed==3 and .zero_masks==1 and
    .enabled_bits==32 and .observed_bits==32'
jq -e '.[-1]==[16,255,48879,65535]' "$work/physical.json"
jq '.observed += [.observed[-1]]' "$work/writes.json" > "$work/duplicate.json"
status=0
"${run[@]}" replay writes duplicate.json > "$work/bad-write" || status=$?
test "$status" = 1
jq -e '.first.kind=="duplicate" and .first.event==16 and .first.accepted_at==14' "$work/bad-write"

# Refuse a stale receipt, then observe the failure even without the lock.
sed -i '6s/"q":63742/"q":63743/' "$work/events.jsonl"
reject 'receipt does not match' "${delivery[@]}" --check
reject '"event":6' "${ram[@]}" "${replay[@]}" --out invalid
test ! -e "$work/invalid"
cp "$src/events.jsonl" "$work"
printf '\n' >> "$work/delivered/mapped.json"
reject 'different file: mapped.json' "${delivery[@]}" --check
cp "$work/plain/mapped.json" "$work/delivered"
"${delivery[@]}" --check > "$work/again"
cmp "$work/report" "$work/again"

# Select direct gates and hard multiplication independently on the same source.
product=("${map[@]}" Product.xum --target up5k.toml)
"${product[@]}" --logic --out gates | jq -e '
    .backend=="gates" and .cells.SB_MAC16==null and .cells.SB_LUT4==147'
sed -i 's/\["-dsp"\]/[]/' "$work/up5k.toml"
reject 'expected 1 SB_MAC16, found 0' "${product[@]}" --require product --out dsp
test ! -e "$work/dsp"
cp experiments/stage52mapping/up5k.toml "$work"
"${product[@]}" --require product --out dsp | jq -e '
    .cells=={"SB_MAC16":1,"SB_DFFSR":32} and .operations.product[0].shape==[8,8] and
    .operations.product[0].at.line==11 and .matches.product[].live_bits==16'
echo 'mapping: replay, physical writes, receipt and delivery recovery passed'
