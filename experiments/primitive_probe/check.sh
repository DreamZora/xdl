#!/bin/sh
# Run from the Xumi repository root.
set -eu
model=${1:?Usage: sh experiments/primitive_probe/check.sh path/to/ice40/cells_sim.v}
dir=$(mktemp -d)
trap 'rm -f "$dir/shift.v" "$dir/test" "$dir/result"; rmdir "$dir"' EXIT
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit v -o "$dir/shift.v"
iverilog -g2012 -DNO_ICE40_DEFAULT_ASSIGNMENTS -s compare -o "$dir/test" \
    "$model" "$dir/shift.v" experiments/primitive_probe/compare.sv
vvp "$dir/test" > "$dir/result" || { cat "$dir/result" >&2; exit 1; }
cat "$dir/result"
grep -Fxq 'PASS: rtl=16/16 adapted=16/16 direct=14/16' "$dir/result"
