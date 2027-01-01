#!/usr/bin/env bash
# Toolchain qualification only. The package has independent tests and reports.
set -euo pipefail
src=$PWD/.github/targets
db=$XUMI_GM_ROOT/share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin
test -s "$db"
test -s "$XUMI_GM_ROOT/cpesim.v"
mkdir "$RUNNER_TEMP/evidence/register"
cd "$RUNNER_TEMP/evidence/register"
cp "$src"/{register.v,register.ccf,bench.v} .
yosys -q -l synthesis.log -p '
    read_verilog register.v
    synth_gatemate -luttree -nomx8 -top capture -json mapped.json
    select -assert-count 1 t:CC_DFF
    write_verilog -norename -noattr mapped.v
'
iverilog -g2012 -s bench -o simulate.vvp bench.v mapped.v /usr/share/yosys/gatemate/cells_sim.v
vvp -N simulate.vvp | tee samples.log
grep -Fx 'PASS 3 captures and 3 holds' samples.log

route=(nextpnr-himbaechel --device CCGM1A1 --json mapped.json --vopt ccf=register.ccf
       --vopt out=route.txt --router router2 --seed 1 --freq 10 --write routed.json
       --report report.json --sdf route.sdf --detailed-timing-report)
if "${route[@]}" --chipdb absent.bin > absent.log 2>&1; then
    echo 'missing database was not rejected' >&2
    exit 1
fi
grep -F 'absent.bin' absent.log
test ! -e route.txt
"${route[@]}" --chipdb "$db" --log route.log
gmpack route.txt image.bit
gmunpack image.bit unpacked.txt
for file in routed.json report.json route.sdf route.txt image.bit unpacked.txt; do
    test -s "$file"
done
