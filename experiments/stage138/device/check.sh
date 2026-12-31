#!/usr/bin/env bash
# Host only. Isolate the actual xumi, ABC, Yosys, Icarus and selected model.
set -euo pipefail
source experiments/stage135replay/isolate.sh "${1:?pass xumi}" "${2:?pass yosys}" "${4:?pass iverilog}" "${5:?pass vvp}"
abc=${3:?pass yosys-abc}
data=${6:?pass Yosys data directory}
add_runtime "$abc"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
here=experiments/stage138/device
cp "$here"/{arbitrate.toml,parallel.toml,hx8k.toml,capture.jsonl,capture.json} "$work"
box=("${BWRAP[@]}" --ro-bind "$abc" /usr/bin/yosys-abc --bind "$work" /project --chdir /project)
for support in "$data"/*.v "$data"/ice40/*.{v,txt}; do
    box+=(--ro-bind "$support" "/usr/share/yosys/${support#"$data"/}")
done
xumi=("${box[@]}" /xumi)
map=("${xumi[@]}" mapping --target hx8k.toml --require ram --yosys /usr/bin/yosys --abc /usr/bin/yosys-abc)
for p in parallel arbitrate; do
    n=4
    if [[ $p == arbitrate ]]; then n=2; fi
    "${xumi[@]}" memory generate "$p.toml" --out "$p"
    "${xumi[@]}" memory "$p/capture.xum" --check "$p/capture.json" |
        jq -e --argjson n "$n" '.status=="matched" and .checked==$n'
    if [[ $p == parallel ]]; then
        replay=(--replay capture.json --vectors capture.jsonl --model-root /usr/share/yosys/ice40
                --iverilog /usr/bin/iverilog --vvp /usr/bin/vvp)
        "${xumi[@]}" "$p/capture.xum" --events capture.jsonl |
            tail -n1 | jq -e '.checked==21 and .events==22 and .status=="ok"'
    else
        replay=()
    fi
    "${map[@]}" "$p/capture.xum" --out "$p-map" "${replay[@]}" |
        jq -e --argjson n "$n" '.status=="mapped" and .cells.SB_RAM40_4K==$n and
            (.matches.ram|length)==$n and all(.matches.ram[]; .live_bits==16)'
done
jq -e '.functional_replay=="passed" and .replay.pins.status=="passed" and
    .replay.pins.checked==16 and .replay.checked==21' "$work/parallel-map/report.json"

# Changing just the declared suffix preserves block count, but must fail attribution.
sed -i 's/"\.0\.0"/".0.1"/' "$work/hx8k.toml"
status=0
"${map[@]}" arbitrate/capture.xum --out wrong > "$work/out" 2> "$work/error" || status=$?
test "$status" = 1
test ! -e "$work/wrong"
test ! -s "$work/out"
grep -Fq 'E_MAPPING' "$work/error"
grep -Fq 'bank_0_0' "$work/error"
cp "$here/hx8k.toml" "$work"
"${map[@]}" arbitrate/capture.xum --out arbitrate-map --check | cmp - "$work/arbitrate-map/report.json"
echo 'HX8K: exact RAM origins, pin replay, wrong suffix and recovery passed'
