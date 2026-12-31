#!/bin/sh
# Linux host harness. The sandbox contains neither these tools nor the checkout.
set -eu
exe=$(realpath "${1:?pass the path to xumi}")
base=$(mktemp -d)
trap 'rm -rf "$base"' EXIT
work=$base/design
mount=$work
mkdir -p "$work/rom" "$base/offline"
cp experiments/stage128trace/assist/*.xum experiments/stage128trace/assist/vectors.jsonl "$work/"
cp experiments/round4/repair/sources/Pair.xum experiments/round4/repair/sources/Slot.xum \
    experiments/round4/repair/sources/Join.xum "$work/"
cp examples/clocks/level.xum examples/clocks/level.jsonl "$work/"
cp examples/storage/rom.hex examples/storage/rom.xum examples/storage/rom.jsonl \
    examples/storage/xumi.toml examples/storage/xumi.lock "$work/rom/"

xumi() {
    rt=/lib/x86_64-linux-gnu
    bwrap --die-with-parent --unshare-all --clearenv \
        --ro-bind "$rt/libgcc_s.so.1" "$rt/libgcc_s.so.1" \
        --ro-bind "$rt/libc.so.6" "$rt/libc.so.6" \
        --ro-bind "$rt/libm.so.6" "$rt/libm.so.6" \
        --ro-bind "$rt/ld-linux-x86-64.so.2" /lib64/ld-linux-x86-64.so.2 \
        --ro-bind "$exe" /xumi --bind "$mount" /design --chdir /design /xumi "$@"
}

check_status() {
    want=$1; shift
    got=0
    xumi "$@" >"$base/result" 2>"$base/err" || got=$?
    if [ "$got" -ne "$want" ]; then
        echo "xumi $*: expected $want, got $got" >&2
        cat "$base/err" "$base/result" >&2
        exit 1
    fi
}

check() {
    jq -e "$1" "$base/result" >/dev/null || {
        cat "$base/result" >&2
        exit 1
    }
}

# Find the offending port using a real simulation diagnostic.
check_status 1 top.xum --sim vectors.jsonl
cp "$base/err" "$work/mismatch.txt"
check_status 0 trace top.xum --mismatch mismatch.txt --json
check '.scope == "static_candidates" and .query.path == "Pair.left" and .query.bits == "0x4"
  and .query.sample == 2 and .rows[1].path == "Pair.b" and .rows[1].reference.line == 2'
check_status 1 trace top.xum --mismatch mismatch.txt --bit 0
grep -q unchanged "$base/err"

# A previous sample is a candidate only across state, not across inputs.
xumi Pair.xum --lib Slot.xum --lib Join.xum --emit netmap -o map.json
xumi Pair.xum --lib Slot.xum --lib Join.xum --emit ir -o ir.json
check_status 0 trace ir.json --netmap map.json --path addr_in --bit 4 --sample 3 \
    --phase before --direction downstream --json
check 'any(.rows[]; .path == "Pair.addr_out" and .sample == 4 and .phase == "before" and .bits == "0x10")
  and any(.rows[]; .path == "Pair.aw.data" and .gates.name == "data")
  and all(.rows[]; (.path | startswith("Pair.w.")) | not)'
check_status 0 trace Pair.xum --lib Slot.xum --lib Join.xum --netmap map.json \
    --path addr_out --sample 4 --phase before --bit 4 --limit 256 --json
check 'any(.rows[]; .path == "Pair.addr_in" and .sample == 3 and .phase == "before")
  and all(.rows[]; .path != "Pair.addr_in" or .sample != 4)'
printf '\n' >>"$work/Slot.xum"
check_status 1 trace Pair.xum --lib Slot.xum --lib Join.xum --netmap map.json --path offer --sample 3
grep -q E_STALE_MAP "$base/err"
cp experiments/round4/repair/sources/Slot.xum "$work/"
check_status 0 trace Pair.xum --lib Slot.xum --lib Join.xum --netmap map.json --path offer --sample 3 --json
check 'any(.rows[]; .path == "Pair.merge.a_ok" and .driver.kind == "connect" and .driver.line == 9)'

# Cross-check the first failure, every observed pin and a newly introduced error.
check_status 1 assist top.xum --sim vectors.jsonl --capture fail.bundle
check '.reproduced and .simulation.observations == 8 and .simulation.differences == 6
  and .simulation.first == {"sample":2,"phase":"after","signal":"left","expected":2,"actual":6,"bits":"0x4"}'
cp "$base/result" "$work/baseline.json"
cp "$work/fail.bundle" "$base/offline/"
mount=$base/offline
check_status 0 --replay-bundle fail.bundle
jq -e --slurpfile old "$work/baseline.json" '.diagnostic == $old[0].diagnostic' "$base/result" >/dev/null
mount=$work
check_status 1 assist top.xum --sim vectors.jsonl --baseline baseline.json --replace top.xum=partial.xum
check '.candidate | .resolved.count == 4 and .remaining.count == 2 and .introduced.count == 1
  and .introduced.first.sample == 1 and .bits.introduced.first.sample == 1 and .bits.resolved.count == 7
  and .bits.remaining.count == 3 and .bits.introduced.count == 2'
printf '\n' >>"$work/top.xum"
check_status 2 assist top.xum --sim vectors.jsonl --baseline baseline.json --replace top.xum=fix.xum
check '.diagnostic.code == "E_STALE"'
check_status 1 --replay-bundle fail.bundle --verify-files
check '.diagnostic.code == "E_STALE"'
cp experiments/stage128trace/assist/top.xum "$work/"
check_status 0 assist top.xum --sim vectors.jsonl --baseline baseline.json --replace top.xum=fix.xum
check '.candidate | .samples == 4 and .observations == 8 and .differences == 0 and .resolved.count == 6'
cmp "$work/top.xum" experiments/stage128trace/assist/top.xum

# The two clocks both transition at event 17. The synchronizer must sample old Q.
check_status 0 assist level.xum --events level.jsonl --path seen_out --event 17 --history 3
check '.simulation.observations == 118 and .simulation.projected_unknown == 3
  and .simulation.differences == 0 and (.query.active | length) == 2
  and [.query.rows[].update.event | select(. != null)] == [17,14,6]'
check_status 0 assist level.xum --events level.jsonl --path seen_out --event 46
check '.query.rows[-1].update.action == "release_hold" and (.query.rows[-1] | has("driver") | not)'

check_status 0 assist rom/xumi.toml --events rom/rom.jsonl --path q --event 2
check '.images.CODE.path == "rom.hex" and .simulation.observations == 5 and
  .query.rows[-1].boundary.init.line == 3 and .query.rows[-1].boundary.image == "CODE"'
printf '0A\nA5\nFF\n' >"$work/rom/rom.hex"
check_status 2 assist rom/xumi.toml --events rom/rom.jsonl
check '.diagnostic.code == "E_LOCK"'
cp examples/storage/rom.hex "$work/rom/"
check_status 0 assist rom/xumi.toml --events rom/rom.jsonl
check '.simulation.differences == 0'
echo 'trace + assist: static paths, checked replay, changes, events, locked ROM and recovery passed'
