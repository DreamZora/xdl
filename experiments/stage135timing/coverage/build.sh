#!/bin/sh
# Build inputs once in a trusted directory; do not issue receipts for unknown artifacts.
set -eu
xumi=$(realpath "${1:?xumi path required}")
base=$(realpath -m "${2:?new output directory required}")
repo=$PWD
mkdir "$base"

route() {
    share=$1
    shift
    if [ "$share" != /usr ]; then
        set -- bwrap --ro-bind / / --bind "$PWD" "$PWD" --ro-bind "$share/share" /usr/share "$@"
    fi
    "$@" --seed 41 --json mapped.json --detailed-timing-report --report report.json --write routed.json >pnr.log 2>&1 || {
        tail -40 pnr.log >&2
        exit 1
    }
}

for case in ram soft dsp blackbox; do
    mkdir "$base/$case"
    cd "$base/$case"
    cp "$repo/experiments/stage52coverage/$case.toml" contract.toml
    case "$case" in
        ram|blackbox)
            cp "$repo/experiments/stage39b/Manual.xum" Ram.xum
            awk 'BEGIN {for (i=0;i<256;i++) printf "%04x\n", (40503*i+23185)%65536}' >data.hex
            "$xumi" Ram.xum --image DATA=data.hex --emit sv -o ram.sv
            if [ "$case" = ram ]; then
                yosys -qp 'read_verilog -sv ram.sv; synth_ice40 -device hx -top Ram -json mapped.json; check -assert'
                grep -v 'addr\[8\]' "$repo/experiments/stage39b/pins.pcf" >pins.pcf
                route "${XUMI_ICE_ROOT:-/usr}" nextpnr-ice40 --hx1k --package tq144 --freq 25 \
                    --placer heap --router router1 --pcf pins.pcf --asc pins.asc
            else
                yosys -qp 'read_verilog -sv ram.sv; synth_ecp5 -top Ram -json mapped.json; check -assert'
                route "${XUMI_ECP_ROOT:-/usr}" nextpnr-ecp5 --85k --package CABGA381 --speed 6 \
                    --router router1 --placer heap --out-of-context --freq 25
            fi
            ;;
        soft|dsp)
            cp "$repo/experiments/stage51timing/Product.xum" .
            "$xumi" Product.xum --emit rtlil -o dut.il
            opt=
            if [ "$case" = dsp ]; then opt=-dsp; fi
            yosys -qp "read_rtlil dut.il; synth_ice40 -device u -top Product $opt; check -assert; scc -expect 0; write_json mapped.json"
            route "${XUMI_ICE_ROOT:-/usr}" nextpnr-ice40 --up5k --package sg48 --freq 50 \
                --timing-allow-fail --asc pins.asc
            ;;
    esac
    sha256sum contract.toml mapped.json routed.json report.json >receipt.txt
    awk 'BEGIN {print "{"} {sub(/\..*/, "", $2); if ($2=="mapped") $2="netlist";
           printf "  \"%s\": \"%s\"%s\n",$2,$1,NR<4?",":""} END {print "}"}' receipt.txt >receipt.json
done
