#!/usr/bin/env bash
# Host-side acceptance. Each invocation sees only the test project, native tools
# and their runtime dependencies, not the repository or a Python installation.
set -euo pipefail
source experiments/stage135replay/isolate.sh "$@"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
src=experiments/stage135replay
cp "$src"/{events.jsonl,contract.json,writes.json} examples/stage58/Tagged.xum "$work"
cp -R examples/stage58/local "$work/local"

box=("${BWRAP[@]}" --bind "$work" /project --chdir /project)

"${box[@]}" /xumi Tagged.xum --extension local --device lab --emit v -o bound.v
map_design() {
    "${box[@]}" /usr/bin/yosys -qp 'read_verilog -lib local/LabTagged.v; read_verilog bound.v; hierarchy -check -top Tagged; proc; flatten; delete t:$scopeinfo; check -assert; write_json mapped.json'
}
map_design
digest() { sha256sum "$work/$1" | cut -d' ' -f1; }
printf '{"contract":"%s","vectors":"%s","netlist":"%s"}\n' \
    "$(digest contract.json)" "$(digest events.jsonl)" "$(digest mapped.json)" >"$work/receipt.json"
run() {
    "${box[@]}" /xumi replay contract.json --netlist mapped.json --vectors events.jsonl \
        --model-root local --yosys /usr/bin/yosys --iverilog /usr/bin/iverilog --vvp /usr/bin/vvp "$@"
}
reject() {
    local status=0
    run --receipt receipt.json >"$work/out" 2>"$work/err" || status=$?
    test "$status" = 2 && test ! -s "$work/out" && grep -Fq "$1" "$work/err"
}
pass() {
    run --receipt receipt.json | jq -e '
        .binding == "checked" and .functional_replay == "passed" and .status == "passed"
        and .checked == 10 and .clocks.clk.checked == 5 and .pins.checked == 7
        and .pins.status == "passed" and .timing == "not_run" and (.versions|length) == 3'
}

pass
# Same event, two changed outputs. Contract order (tag_q, q) breaks the tie.
sed -i '8s/"q":1,"tag_q":0/"q":0,"tag_q":1/' "$work/events.jsonl"
reject 'receipt does not match'
status=0
run >"$work/difference" || status=$?
test "$status" = 1
jq -e '.pins.status == "passed" and .mismatches == 1 and
       .first == {event:8, port:"tag_q", expected:"1", actual:"0"}' "$work/difference"
cp "$src/events.jsonl" "$work"
echo '// changed' >>"$work/local/LabTagged.v"
reject 'model mismatch'
cp examples/stage58/local/LabTagged.v "$work/local"
# A repinned model with an extra output must fail even though no vector uses it.
pin_model() {
    jq --arg digest "$(digest local/LabTagged.v)" '.model.files["LabTagged.v"] = $digest' \
        "$src/contract.json" >"$work/contract.json"
}
sed -i 's/TAG_Q);/TAG_Q, extra);/; s/endmodule/assign extra = 0; endmodule/' "$work/local/LabTagged.v"
pin_model
status=0
run >"$work/out" 2>"$work/err" || status=$?
test "$status" = 2
grep -Fq 'model interface mismatch: LabTagged' "$work/err"

# Swap both lanes and the reset encoding. All values still match, but actual
# D, TAG, Q and TAG_Q connections in the rebuilt netlist are reversed.
mv "$work/mapped.json" "$work/original.json"
sed "s/2'b10/2'b01/g" examples/stage58/local/LabTagged.v >"$work/local/LabTagged.v"
pin_model
sed -i 's/[.]D(d)/.D(tag)/; s/[.]TAG(tag)/.TAG(d)/; s/[.]Q(q)/.Q(tag_q)/; s/[.]TAG_Q(tag_q)/.TAG_Q(q)/' "$work/bound.v"
map_design
status=0
run >"$work/links" || status=$?
test "$status" = 1
jq -e '.functional_replay == "passed" and .pins.status == "failed" and
       .pins.mismatches == [["d","pipe.physical.D"],["tag","pipe.physical.TAG"],
                            ["q","pipe.physical.Q"],["tag_q","pipe.physical.TAG_Q"]]' "$work/links"
mv "$work/original.json" "$work/mapped.json"
cp examples/stage58/local/LabTagged.v "$work/local"
cp "$src/contract.json" "$work"
pass
writes=("${box[@]}" /xumi replay writes writes.json)
"${writes[@]}" | jq -e '.status == "matched" and .observed_bits == 4 and .fragments == 2'
sed -i 's/\[15, 2, 67, 64\], //' "$work/writes.json"
status=0
"${writes[@]}" >"$work/missing" || status=$?
test "$status" = 1
jq -e '.first.event == 15 and .first.accepted_at == 8 and .first.missing == 64' "$work/missing"
cp "$src/writes.json" "$work"
"${writes[@]}" | jq -e '.status == "matched"'
