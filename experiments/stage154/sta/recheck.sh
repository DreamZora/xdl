#!/usr/bin/env bash
# Run the design and timing commands without the repository or host Python.
set -euo pipefail
d=experiments/stage154/sta
target=extensions/ihp/sg13g2_v131_native
xumi=$(realpath "${1:?pass xumi}")
libs=$(realpath "${XUMI_LIBERTY:?provide the SG13G2 Liberty directory}")
yosys=$(command -v yosys)
abc=$(command -v yosys-abc)
sta=$(command -v sta)
share=$(dirname "$(dirname "$yosys")")/share/yosys
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$d"/{two_lane.xum,pins.xumt,independent.toml,common.toml} examples/stage61/Toggle.xum "$work/"
python3 -m experiments.stage154.sta.reference "$work"
sed -e 's/offer = offer_a/offer = temp/' -e 's/offer = offer_b/offer = offer_a/' \
    -e 's/offer = temp/offer = offer_b/' "$work/two_lane.xum" >"$work/miswired.xum"
sed 's/(waiting \& take) ? arrived : ack/(waiting \& !take) ? arrived : ack/' \
    "$work/Toggle.xum" >"$work/reversed.xum"
sed '/right.ack ->/d' "$work/independent.toml" >"$work/missing.toml"
sed 's/left.req -> two_lane.left.xumi$arrived$meta/left.xumi$arrived$meta -> two_lane.left.arrived/' \
    "$work/independent.toml" >"$work/second.toml"
sed '/reset emit_rst/d' "$work/pins.xumt" >"$work/omit.xumt"
sed 's/-0.01ns/-1.0ns/' "$work/pins.xumt" >"$work/hold.xumt"
sed 's/= 8ns/= 0.6ns/; s/= 12ns/= 0.9ns/' "$work/pins.xumt" >"$work/short.xumt"
sed 's/24 ns/1.8 ns/' "$work/common.toml" >"$work/short.toml"

source experiments/stage135replay/isolate.sh "$xumi" "$yosys" "$(command -v iverilog)" "$(command -v vvp)"
add_runtime "$abc" "$sta"
BWRAP+=(--ro-bind "$abc" /usr/bin/abc --ro-bind "$sta" /usr/bin/sta
        --ro-bind /usr/share/tcltk/tcl8.6 /usr/share/tcltk/tcl8.6
        --bind "$work" /project --chdir /project)
for file in "$share"/*.v; do BWRAP+=(--ro-bind "$file" "/usr/share/yosys/${file##*/}"); done
for file in "$target"/{target,device,register,opensta}.toml; do
    BWRAP+=(--ro-bind "$file" "/target/${file##*/}")
done
for file in "$libs"/sg13g2_stdcell_*.lib; do
    BWRAP+=(--ro-bind "$file" "/liberty/${file##*/}")
done

run() {
    local want=$1 code=0
    shift
    "${BWRAP[@]}" -- /xumi "$@" >"$work/output" 2>"$work/error" || code=$?
    if (( want != code )); then
        tail -c 1600 "$work/output" >&2
        cat "$work/error" >&2
        echo "expected $want, got $code for $*" >&2
        exit 1
    fi
}
run 1 two_lane.xum --lib reversed.xum --events events.jsonl
test "$(wc -l <"$work/output")" -eq 13
grep -F 'event 14 signal=valid_a expected=0 actual=1' "$work/error"
run 1 miswired.xum --lib Toggle.xum --events events.jsonl
test "$(wc -l <"$work/output")" -eq 19
grep -F 'event 20 signal=space_a expected=0 actual=1' "$work/error"
run 0 two_lane.xum --lib Toggle.xum --events events.jsonl
tail -1 "$work/output" | jq -e '.engine=="interpreter" and .checked==1080' >/dev/null

if [[ -n ${2:-} ]]; then
    BWRAP+=(--ro-bind "$(realpath "$2")" /jit)
    "${BWRAP[@]}" -- /jit two_lane.xum --lib Toggle.xum --events events.jsonl --engine orc >"$work/jit"
    tail -1 "$work/jit" | jq -e '.engine=="orc" and .checked==1080' >/dev/null
    cmp <(head -n -1 "$work/output") <(head -n -1 "$work/jit")
    echo 'Static ORC: 1080 events'
fi

timing() {
    local want=$1 file=$2 constraints=$3 relation=$4
    shift 4
    run "$want" timing "$file.xum" --lib Toggle.xum --timing "$constraints.xumt" \
        --relation "$relation.toml" --target /target/target.toml --liberty /liberty \
        --yosys /usr/bin/yosys --abc /usr/bin/abc --sta /usr/bin/sta "$@"
}

timing 2 two_lane omit common --out rejected
jq -e '.code=="E_BUDGET" and (.error|contains("emit_rst"))' "$work/error" >/dev/null
timing 2 two_lane pins second --out rejected
jq -e '.code=="E_WAIVER" and (.error|contains("left.arrived"))' "$work/error" >/dev/null
timing 3 two_lane pins missing --out missing
jq -e '.unresolved==["two_lane.right.ack -> two_lane.right.xumi$confirmed$meta"]
       and all(.views[]; .observed==158 and .waived==6)' "$work/output" >/dev/null
timing 1 two_lane hold common --out hold
jq -e 'all(.views[]; .min.violations==4 and .max.violations==0)
       and .views.fast_1p32V_m40C.min.worst.slack_fs == -812334' "$work/output" >/dev/null
timing 1 two_lane short short --out setup
jq -e 'all(.views[]; .max.violations>0 and .min.violations==0)
       and .views.slow_1p08V_125C.max.worst.slack_fs == -1322676' "$work/output" >/dev/null

timing 0 miswired pins common --out swapped
for mode in common independent; do
    timing 0 two_lane pins "$mode" --out "$mode"
    timing 0 two_lane pins "$mode" --verify-report "$mode/report.json"
    jq -e '.verified' "$work/output" >/dev/null
done
python3 -m experiments.stage154.sta.endpoints "$work"
cmp "$work/common/mapped.v" "$work/independent/mapped.v"
python3 -m experiments.stage154.sta.replay "$work" "$libs" "$xumi"
