#!/bin/sh
set -eu
here=$(dirname "$0")
out=${3:?usage: check.sh Xumi XILINX_CELLS_SIM_V NEW_OUTPUT_DIRECTORY}
mkdir "$out"
"$1" "$here/../dual_port.xum" --emit v -o "$out/dual_port.v"
cp "$here/xc7_pair.v" "$here/bench.sv" "$out/"
cp "$2" "$out/cells_sim.v"
cd "$out"

iverilog -g2005 -tnull dual_port.v xc7_pair.v
iverilog -g2012 -s bench -o rtl dual_port.v xc7_pair.v bench.sv
vvp rtl
yosys -ql map.log -p 'read_verilog xc7_pair.v;
    synth_xilinx -family xc7 -noiopad -noclkbuf -top xc7_pair -json mapped.json;
    check -assert; select -assert-count 1 t:RAMB18E1; write_verilog -noattr mapped.v'

# Inspect the supplied model as HDL, not with the synthesizer's -lib option.
yosys -ql model.log -p 'read_verilog cells_sim.v; hierarchy -top RAMB18E1;
    select -list-mod =RAMB18E1 =A:blackbox %i'
if grep -qx RAMB18E1 model.log; then
    echo "RAMB18E1: supplied model is a black box" >&2
fi
iverilog -g2012 -DMAPPED -s bench -o netlist mapped.v cells_sim.v bench.sv
vvp netlist
