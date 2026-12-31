#!/usr/bin/env bash
# Drive real synthesis/STA in a new mount/network namespace; jq stays on the host.
set -euo pipefail
xumi=$(realpath "${1:?xumi required}")
target=$(realpath "${2:-extensions/ihp/sg13g2_v131_native}")
liberty=$(realpath "${XUMI_LIBERTY:?directory of pinned Liberty files}")
yosys=$(command -v yosys)
abc=$(command -v yosys-abc)
sta=$(command -v sta)
share=$(dirname "$(dirname "$yosys")")/share/yosys
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp"/{inputs,results}
cp -r examples/stage10 "$tmp/inputs/"
cp examples/stage61/{EventMeter,Toggle}.xum examples/stage63/{budgets.xumt,reviewed.toml} \
    examples/stage67/Recovery.xum examples/clocks/level.xum experiments/stage24/{generated,level}.xumt \
    experiments/stage24/{unknown,level-async,generated}.toml experiments/stage15/{Ram.xum,ram.xumt} "$tmp/inputs/"
mkdir "$tmp/inputs/area"
cp experiments/stage67area/{budgets.xumt,related.toml} "$tmp/inputs/area/"
sed 's/next right = rhs/next right = lhs/' examples/stage10/PipeAdd.xum >"$tmp/inputs/lost.xum"
sed 's/-0.05ns/-0.2ns/' examples/stage10/ports.xumt >"$tmp/inputs/hold.xumt"
sed 's/xumi\$sampled\$meta/sampled/' experiments/stage24/level-async.toml >"$tmp/inputs/wrong.toml"

sandbox=(bwrap --unshare-all --clearenv --die-with-parent --dev /dev --proc /proc --tmpfs /tmp
    --ro-bind "$xumi" /xumi --ro-bind /bin/sh /bin/sh
    --ro-bind "$yosys" /usr/bin/yosys --ro-bind "$abc" /usr/bin/abc --ro-bind "$sta" /usr/bin/sta
    --ro-bind /usr/share/tcltk/tcl8.6 /usr/share/tcltk/tcl8.6
    --ro-bind "$tmp/inputs" /inputs --bind "$tmp/results" /results --chdir /inputs)
for file in "$share"/*.v; do sandbox+=(--ro-bind "$file" "/usr/share/yosys/${file##*/}"); done
for file in "$target"/{target,device,register,opensta}.toml; do
    sandbox+=(--ro-bind "$file" "/target/${file##*/}")
done
for file in "$liberty"/sg13g2_stdcell_*.lib; do sandbox+=(--ro-bind "$file" "/liberty/${file##*/}"); done
while read -r path; do
    [[ $path != *python* ]]
    sandbox+=(--ro-bind "$path" "$path")
done < <(ldd "$xumi" "$yosys" "$abc" "$sta" /bin/sh |
    awk '/^\t/ {if ($3 ~ /^\//) print $3; else if ($1 ~ /^\//) print $1}' | sort -u)

run() {
    local code=0 expected=$1
    shift
    "${sandbox[@]}" -- /xumi "$@" >"$tmp/result" 2>"$tmp/error" || code=$?
    if [[ $code != "$expected" ]]; then
        cat "$tmp/error" "$tmp/result" >&2
        echo "expected $expected, got $code: $*" >&2
        exit 1
    fi
    if [[ $code == 2 ]]; then
        jq -r '.code' "$tmp/error"
    else
        jq -r '[.top,.status,(.views|map(.observed)|add // 0),(.views|map(.waived)|add // 0),(.views|map(.violations)|add // 0)] | @tsv' "$tmp/result"
    fi
}
tools=(--target /target/target.toml --yosys /usr/bin/yosys --abc /usr/bin/abc --sta /usr/bin/sta --liberty /liberty)
pipe=(timing stage10/PipeAdd.xum "${tools[@]}")
cross=(clockpaths level.xum "${tools[@]}")
run 0 timing stage10/xumi.toml --export-only --out /results/export
jq -e '.status=="not_run" and .views=={}' "$tmp/result" >/dev/null
run 2 "${pipe[@]}" --timing stage10/p10.xumt --out /results/pipe
grep -q E_BUDGET "$tmp/error"
normal=(--timing stage10/p10.xumt --timing stage10/ports.xumt --check-sdc /results/export/design.sdc)
run 2 timing lost.xum "${tools[@]}" "${normal[@]}" --out /results/pipe
grep -Fq 'E_PATH: rhs[0]: lost fanout' "$tmp/error"
run 0 "${pipe[@]}" "${normal[@]}" --out /results/pipe
jq -e '(.views|length)==3 and all(.views[]; .observed==82 and .expected==82) and
       .views.slow_1p08V_125C.max.worst.slack_fs==8533904 and
       .views.fast_1p32V_m40C.min.worst.slack_fs==127701 and
       (.views.slow_1p08V_125C.max.worst.start_sources[0].file|endswith("PipeAdd.xum"))' "$tmp/result" >/dev/null
run 1 "${pipe[@]}" --timing stage10/p1.xumt --timing stage10/ports.xumt --out /results/setup
jq -e '.views.slow_1p08V_125C.max | .violations==16 and .worst.slack_fs == -466097' "$tmp/result" >/dev/null
run 1 "${pipe[@]}" --timing stage10/p10.xumt --timing hold.xumt --out /results/hold
jq -e '.views.fast_1p32V_m40C.min | .violations==5 and .worst.slack_fs == -22299' "$tmp/result" >/dev/null
run 0 timing Ram.xum -P W=2 -P D=2 --timing ram.xumt "${tools[@]}" --out /results/ram
jq -e 'all(.views[]; .observed==64) and .resources.memories["Ram.cells"].distinct_word_registers==4' "$tmp/results/ram/report.json" >/dev/null
run 3 "${cross[@]}" --timing level.xumt --relation unknown.toml --out /results/unknown
jq -e '(.unresolved|length)==1 and all(.views[]; .observed==4 and .points[1].interval_fs==3000000)' "$tmp/results/unknown/report.json" >/dev/null
run 2 "${cross[@]}" --timing level.xumt --relation wrong.toml --out /results/async
grep -q E_WAIVER "$tmp/error"
run 0 "${cross[@]}" --timing level.xumt --relation level-async.toml --out /results/async
jq -e 'all(.views[]; .observed==2 and .waived==2 and .points[2].stage==2)' "$tmp/results/async/report.json" >/dev/null
run 0 "${cross[@]}" --timing generated.xumt --relation generated.toml --out /results/board
jq -e '.clocks.clk_dst.generated and all(.views[]; .observed==4 and .points[1].interval_fs==10000000)' "$tmp/results/board/report.json" >/dev/null
run 0 timing EventMeter.xum --lib Toggle.xum --timing budgets.xumt --relation reviewed.toml "${tools[@]}" --out /results/dual
jq -e 'all(.views[]; .expected==124 and .observed==120 and .waived==4 and .missing==0) and
       .resources.registers==12 and .endpoint_inventory.counts.timed==12' "$tmp/results/dual/report.json" >/dev/null
run 0 timing Recovery.xum -P MODE=1 --timing area/budgets.xumt --relation area/related.toml "${tools[@]}" --out /results/area
jq -e '.endpoint_inventory.counts=={timed:15,unused:1,constant:2,missing:0} and
       .endpoint_inventory.ports.uncertain.valid_from=="after_reset"' "$tmp/results/area/report.json" >/dev/null
log=$tmp/results/pipe/typ_1p20V_25C.log
mv "$log" "$tmp/log"
sed '0,/^CHECK /{ /^CHECK /d; }' "$tmp/log" >"$log"
run 2 "${pipe[@]}" "${normal[@]}" --verify-report /results/pipe/report.json
grep -q E_STALE_REPORT "$tmp/error"
mv "$tmp/log" "$log"
run 0 "${pipe[@]}" "${normal[@]}" --verify-report /results/pipe/report.json
jq -e '.verified' "$tmp/result" >/dev/null
