#!/usr/bin/env bash
# Smoke test the two independent inputs against the selected upstream tools.
# This probes the tools only. The package run and its checked replay are separate.
set -euo pipefail
x=$(realpath -e "$1")
out=$(realpath -m "$2")
root=$PWD
src=$root/experiments/stage181
pkg=$root/extensions/gatemate/ccgm1a1
db=$XUMI_GM_ROOT/share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin
mkdir "$out"
for design in pulse_count masked_bank; do
    mkdir "$out/$design"
    cd "$out/$design"
    opts=()
    if [[ $design == masked_bank ]]; then opts=(--image "DATA=$src/table.hex"); fi
    "$x" "$src/$design.xum" "${opts[@]}" --emit v -o design.v
    yosys -q -s "$pkg/synth.ys"
    jq -r --arg top "$design" '.modules[$top].cells | map(.type) | group_by(.) | map({key:.[0],value:length}) | from_entries' mapped.json
    nextpnr-himbaechel --device CCGM1A1 --chipdb "$db" --json mapped.json \
        --vopt "ccf=$src/$design.ccf" --vopt out=route.txt --router router2 \
        --freq 10 --seed 1 --write routed.json --report report.json \
        --sdf route.sdf --detailed-timing-report --log route.log
    gmpack route.txt image.bit
    gmunpack image.bit unpacked.txt
    gmpack unpacked.txt roundtrip.bit
    cmp image.bit roundtrip.bit
    jq .fmax report.json
done
