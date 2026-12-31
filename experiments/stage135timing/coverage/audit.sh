#!/bin/bash
# Host-side verifier. The sandbox receives no repository, Python, jq or nextpnr.
set -euo pipefail
xumi=$(realpath "${1:?xumi path required}")
base=$(realpath "${2:?build directory required}")
yosys=$(command -v yosys)
iverilog=$(command -v iverilog)
ivl=$(dirname "$(dirname "$iverilog")")/lib/x86_64-linux-gnu/ivl
models=$(dirname "$(dirname "$yosys")")/share/yosys

sandbox=(bwrap --unshare-all --die-with-parent --clearenv --proc /proc --dev /dev --tmpfs /tmp
    --ro-bind "$xumi" /xumi --ro-bind /bin/sh /bin/sh
    --ro-bind "$iverilog" /usr/bin/iverilog --ro-bind "$ivl" /usr/lib/x86_64-linux-gnu/ivl
    --ro-bind "$yosys" /usr/bin/yosys)
libs=$(ldd "$xumi" "$yosys" "$iverilog" "$ivl"/{ivl,ivlpp,vvp.tgt,*.vpi} /bin/sh |
    awk '/^\t/ {if ($3 ~ /^\//) print $3; else if ($1 ~ /^\//) print $1}' | sort -u)
for lib in $libs; do
    [[ $lib != *python* ]]
    sandbox+=(--ro-bind "$lib" "$lib")
done

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# This verifier's original stage 52 reference, independent of the candidate checkout.
revision=fb5c58907d8a514e14e3c75c999bb85de44896bfa8d0cb5a5bf4947d38098ecd
reference="$revision:experiments/stage52coverage/results.json"
if ! git -C "$(dirname "$0")" cat-file blob "$reference" >"$tmp/reference.json"; then
    echo "cannot read archived input $reference; check Git history" >&2
    exit 1
fi

audit() {
    local name=$1 expected=$2
    shift 2
    local dir=$base/$name code=0
    local -a binds=()
    local arch=ice40
    if [[ $name == blackbox ]]; then arch=ecp5; fi
    for file in "$models/$arch"/cells_sim.v "$models/$arch"/cells_*.vh; do
        [[ -f $file ]] && binds+=(--ro-bind "$file" "/model/${file##*/}")
    done
    "${sandbox[@]}" "${binds[@]}" \
        --ro-bind "$dir/contract.toml" /input/contract.toml --ro-bind "$dir/mapped.json" /input/mapped.json \
        --ro-bind "$dir/routed.json" /input/routed.json --ro-bind "$dir/receipt.json" /input/receipt.json \
        --ro-bind "${report:-$dir/report.json}" /input/report.json --chdir /input \
        -- /xumi coverage contract.toml --netlist mapped.json --routed routed.json --report report.json "$@" \
        >"$tmp/audit.json" 2>"$tmp/log" || code=$?
    if [[ $code != "$expected" ]]; then
        cat "$tmp/log" "$tmp/audit.json" >&2
        echo "$name: expected exit $expected, got $code" >&2
        exit 1
    fi
}

elaborate=(--elaborate --iverilog /usr/bin/iverilog --yosys /usr/bin/yosys)
bound=(--receipt receipt.json --model-root /model)
report=$base/soft/report.json audit ram 2 "${bound[@]}"
grep -q 'E_COVERAGE: receipt does not match artifacts' "$tmp/log"
audit ram 1 --receipt receipt.json "${elaborate[@]}"
jq -e '.model.status == "missing_model"' "$tmp/audit.json" >/dev/null
audit ram 1 "${bound[@]}" --elaborate --iverilog /missing --yosys /usr/bin/yosys
jq -e '.model.status == "tool_unavailable"' "$tmp/audit.json" >/dev/null
audit ram 1 "${bound[@]}"
jq -e '.model.status == "files_checked"' "$tmp/audit.json" >/dev/null
audit ram 1 --model-root /model "${elaborate[@]}"
jq -e '.binding == "unchecked" and .model.status == "elaborated" and (.selected_checks_passed|not)' "$tmp/audit.json" >/dev/null

# Remove one same-clock data endpoint from a real report. No new receipt is issued.
jq '[.detailed_net_timings[].endpoints[] | select((.cell|startswith("sink_")) and (.port|test("^I[0-3]$")))] | first | {cell,port}' \
    "$base/ram/report.json" >"$tmp/pin.json"
jq --slurpfile pin "$tmp/pin.json" '.detailed_net_timings[].endpoints |= map(select({cell,port} != $pin[0]))' \
    "$base/ram/report.json" >"$tmp/drop.json"
report=$tmp/drop.json audit ram 1 --model-root /model
jq -e --slurpfile pin "$tmp/pin.json" '.timing | .missing == $pin and .status == "incomplete" and .measured_pins == 15 and .required_pins == 16' \
    "$tmp/audit.json" >/dev/null

for name in dsp soft blackbox ram; do
    code=1
    if [[ $name == ram ]]; then code=0; fi
    audit "$name" "$code" "${bound[@]}" "${elaborate[@]}"
    # Source attributes may contain installation paths. Compare the inputs with
    # this build's receipt and the complete result with the independent archive.
    jq -e --arg name "$name" --slurpfile got "$tmp/audit.json" --slurpfile receipt "$base/$name/receipt.json" \
        '(.cases[$name].coverage | .inputs = $receipt[0]) == $got[0]' "$tmp/reference.json" >/dev/null
    jq -r --arg name "$name" '[$name,.model.status,.timing.status,.timing.measured_pins,.timing.required_pins,.timing.slack_ps] | @tsv' "$tmp/audit.json"
done
