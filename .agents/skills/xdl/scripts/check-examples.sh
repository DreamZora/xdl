#!/bin/sh
# Host-side regression for the bundled circuits. No generated inputs or Python.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: sh check-examples.sh PATH_TO_XDL STDLIB_ROOT [interpreter|orc]" >&2
    exit 2
fi
case "$1" in
    /*) x=$1 ;;
    */*) x=$PWD/$1 ;;
    *) x=$(command -v "$1") || { echo "Cannot find $1" >&2; exit 2; } ;;
esac
std=$(CDPATH= cd -P "$2" && pwd)
engine=${3:-interpreter}
tmp=$(mktemp -d)
tmp=$(CDPATH= cd -P "$tmp" && pwd)
trap 'rm -rf "$tmp"' EXIT
cd "$(dirname "$0")/../assets"

check() {
    circuit=$1; mode=$2; rows=$3; shift 3
    "$x" "$circuit" "$@" "$mode" "$rows" --engine "$engine" > "$tmp/run"
    count=$(awk 'END {print NR}' "$rows")
    summary=$(tail -n 1 "$tmp/run")
    if ! printf '%s\n' "$summary" | grep -Eq "\"checked\":$count[,}]" ||
       ! printf '%s\n' "$summary" | grep -Fq "\"engine\":\"$engine\""; then
        echo "$circuit: expected $count checked rows on $engine, got $summary" >&2
        exit 1
    fi
    printf '%s: %s\n' "$rows" "$summary"
}

check adder/adder.xdl --sim adder/test.jsonl
check blink/blink.xdl --sim blink/eight_hz.jsonl -P CLK_HZ=8
check lanes/lanes.xdl --sim lanes/test.jsonl
check lanes/lanes.xdl --sim lanes/reverse.jsonl -P REVERSE=true
check signed/scale.xdl --sim signed/test.jsonl --library-root signed/lib
check ram/masked_store.xdl --sim ram/masked_store.jsonl
check crossing/alarm_bridge.xdl --events crossing/alarm_bridge.jsonl
check stream/pixel_pipe.xdl --sim stream/pixel_pipe.jsonl --library-root "$std"
check pair/counter_pair.xdl --sim pair/test.jsonl --lib pair/counter.xdl

"$x" project lanes/xdl.toml --matrix > "$tmp/matrix"
for fmt in v sv rtlil gates; do
    "$x" blink/blink.xdl --emit "$fmt" -o "$tmp/blink.$fmt"
    test -s "$tmp/blink.$fmt"
done

# The basic check alone misses a dropped clear. Confirm that the stronger
# vector catches the intended failure before accepting the replacement.
cd pair
check counter_pair.xdl --sim smoke.jsonl --lib fault/counter.xdl
set -- counter_pair.xdl --lib fault/counter.xdl
rc=0
"$x" "$@" --sim test.jsonl --engine "$engine" >"$tmp/out" 2>"$tmp/error" || rc=$?
test "$rc" = 1
grep -Fq 'sample 4 phase=after signal=a expected=0 actual=1' "$tmp/error"
echo "Expected fault reproduced: sample 4, after, a=1 instead of 0."
"$x" trace "$@" --sim test.jsonl --mismatch "$tmp/error" --history 3 --json > "$tmp/trace"
"$x" assist "$@" --review review.json --compact > "$tmp/base"
"$x" assist "$@" --review review.json --compact --baseline "$tmp/base" \
    --replace fault/counter.xdl=counter.xdl --full > "$tmp/preview"
set -- mutants counter_pair.xdl --lib counter.xdl --plan mutants.json
rc=0
"$x" "$@" >"$tmp/report" || rc=$?
test "$rc" = 1
"$x" "$@" --replay "$tmp/report"
echo "All eight examples passed, including fault detection and the corrected preview."
