#!/bin/sh
# Host-side checks for the bundled circuits and inline examples.
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: sh check-examples.sh PATH_TO_XUMI STDLIB_ROOT [interpreter|orc]" >&2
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

# Compile what readers see, not a separate copy of each example.
if [ "$(wc -c < ../SKILL.md)" -gt 2000 ]; then
    echo "Move detailed Xumi guidance to a focused reference (SKILL.md exceeds 2000 bytes)." >&2
    exit 1
fi
inline() {
    source=$1; name=$2; shift 2
    sed -n "/^module $name\[/,/^}/p" "$source" > "$tmp/$name.xum"
    cat > "$tmp/$name.jsonl"
    check "$tmp/$name.xum" --sim "$tmp/$name.jsonl" "$@"
}

inline ../SKILL.md tag_word <<'JSONL'
{"inputs":{"d":9},"expect":{"q":25}}
JSONL
inline ../SKILL.md tag_word -P MARK=false <<'JSONL'
{"inputs":{"d":9},"expect":{"q":9}}
JSONL
inline ../references/language.md pick -P INDEX=3 <<'JSONL'
{"inputs":{"data":8},"expect":{"q":1}}
{"inputs":{"data":128},"expect":{"q":0}}
JSONL
inline ../references/language.md word_ops <<'JSONL'
{"inputs":{"d":250},"expect":{"inverted":5,"half":253}}
{"inputs":{"d":3},"expect":{"inverted":252,"half":1}}
JSONL
inline ../references/clocking.md io_reference <<'JSONL'
{"inputs":{"d":9},"expect":{"q":9}}
{"inputs":{"d":2},"expect":{"q":2}}
JSONL

inline ../references/language.md optional_sample <<'JSONL'
{"inputs":{"rst":1,"en":1,"d":255},"expect":{"q":0}}
{"inputs":{"rst":0,"en":1,"d":71},"expect":{"q":71}}
{"inputs":{"rst":0,"en":0,"d":84},"expect":{"q":71}}
JSONL
inline ../references/language.md optional_sample -P KEEP=false <<'JSONL'
{"inputs":{"rst":1,"en":1,"d":255},"expect":{"q":0}}
{"inputs":{"rst":0,"en":1,"d":71},"expect":{"q":0}}
JSONL

check adder/adder.xum --sim adder/test.jsonl
check blink/blink.xum --sim blink/eight_hz.jsonl -P CLK_HZ=8
"$x" blink/blink.xum --timing blink/board.xumt --emit timing > "$tmp/timing"
grep -Eq '"period_ns":[[:space:]]*"20"' "$tmp/timing"
if "$x" blink/blink.xum --timing blink/board.xumt --emit timing -P CLK_HZ=8 2>"$tmp/error"; then exit 1; fi
grep -Fq 'E_TIMING_CONFLICT' "$tmp/error"
check lanes/lanes.xum --sim lanes/test.jsonl
check lanes/lanes.xum --sim lanes/reverse.jsonl -P REVERSE=true
check signed/scale.xum --sim signed/test.jsonl --library-root signed/lib
check ram/masked_store.xum --sim ram/masked_store.jsonl
check crossing/alarm_bridge.xum --events crossing/alarm_bridge.jsonl
check stream/pixel_pipe.xum --sim stream/pixel_pipe.jsonl --library-root "$std"
check pair/counter_pair.xum --sim pair/test.jsonl --lib pair/counter.xum

"$x" project lanes/xumi.toml --matrix > "$tmp/matrix"
"$x" project lanes/xumi.toml --config direct --summary > "$tmp/check"
for key in checked samples after_values; do
    grep -Eq "\"$key\":[[:space:]]*3[,}]" "$tmp/check"
done
"$x" project lanes/xumi.toml --config reversed --summary --emit sv --map -o "$tmp/lanes.sv"
"$x" project lanes/xumi.toml --config reversed --verify-map "$tmp/lanes.sv.map.json" --verify-sv "$tmp/lanes.sv"
"$x" assist pair/counter_pair.xum --lib pair/counter.xum --context --path counter_pair.right.count --example sync > "$tmp/context"
grep -Fq 'counter_pair.right.count' "$tmp/context"
set -- pair/counter_pair.xum --lib pair/fault/counter.xum --sim pair/test.jsonl
"$x" wave "$@" --probe counter_pair.left.count --probe counter_pair.left.take --on-failure --history 2 --out "$tmp/bad.vcd" > "$tmp/first.json" || test "$?" = 1
test -s "$tmp/bad.vcd"
"$x" trace "$@" --mismatch "$tmp/first.json" --history 3 --json > "$tmp/trace"
for fmt in v sv rtlil gates; do
    "$x" blink/blink.xum --emit "$fmt" -o "$tmp/blink.$fmt"
    test -s "$tmp/blink.$fmt"
done

"$x" blink/blink.xum --emit sv --map -o "$tmp/paired.sv"
cmp "$tmp/blink.sv" "$tmp/paired.sv"
"$x" blink/blink.xum --verify-map "$tmp/paired.sv.map.json" --verify-sv "$tmp/paired.sv"

# The table and path used by readers are the fixtures for the native tools.
sed -n '/^#param N$/,/^#end$/p' ../references/compiler.md > "$tmp/windows.in"
printf 'N=2\nBASE=[32,128]\n' > "$tmp/values.toml"
set -- expand "$tmp/windows.in" --root "$tmp" --config "$tmp/values.toml" -o "$tmp/windows.h"
"$x" "$@" > "$tmp/receipt"
grep -Fxq '#define WINDOW_1 128u' "$tmp/windows.h"
printf 'N=2\nBASE=[32,129]\n' > "$tmp/values.toml"
if "$x" "$@" --check > "$tmp/receipt" 2>"$tmp/error"; then exit 1; fi
grep -Fq 'windows.in:4: E_REQUIRE:' "$tmp/error"
grep -Fq 'i=1' "$tmp/error"
sed -n '/^{$/,/^}$/p' ../references/chains.md > "$tmp/path.json"
"$x" wiring emit "$tmp/path.json" chain --library-root "$std" > "$tmp/relay.xum"
"$x" wiring check "$tmp/path.json" "$tmp/relay.xum" --library-root "$std" > "$tmp/path-check"

# Keep the same link width but infer its type from the documented endpoint.
sed -n '/^module producer(/,/^}/p' ../references/chains.md > "$tmp/producer.xum"
sed 's/"width": 8/"payload": {"source":"producer.xum","port":"dst.data"}/' \
    "$tmp/path.json" > "$tmp/typed.json"
"$x" wiring plan "$tmp/typed.json" --library-root "$std" > "$tmp/plan"
"$x" wiring emit "$tmp/typed.json" chain --library-root "$std" > "$tmp/typed.xum"
grep -Fq 'T = Reading' "$tmp/typed.xum"
sed 's/sint\[7\]/uint[7]/' "$tmp/typed.xum" > "$tmp/wrong-sign.xum"
if "$x" wiring check "$tmp/typed.json" "$tmp/wrong-sign.xum" --library-root "$std" \
    > "$tmp/sign-check" 2>"$tmp/error"; then exit 1; fi
grep -Fq 'payload layout mismatch' "$tmp/error"
"$x" wiring check "$tmp/typed.json" "$tmp/typed.xum" --library-root "$std" > "$tmp/sign-check"
cat > "$tmp/typed.jsonl" <<'JSONL'
{"inputs":{"rst":1,"src_valid":0,"src_data":0,"dst_ready":0},"expect":{"src_ready":1,"dst_valid":0,"dst_data":0}}
{"inputs":{"rst":0,"src_valid":1,"src_data":253,"dst_ready":0},"expect":{"src_ready":1,"dst_valid":0,"dst_data":0}}
{"inputs":{"rst":0,"src_valid":0,"src_data":0,"dst_ready":0},"expect":{"src_ready":1,"dst_valid":1,"dst_data":253}}
{"inputs":{"rst":0,"src_valid":0,"src_data":0,"dst_ready":1},"before":{"src_ready":1,"dst_valid":1,"dst_data":253},"expect":{"src_ready":1,"dst_valid":0,"dst_data":0}}
JSONL
check "$tmp/typed.xum" --sim "$tmp/typed.jsonl" --library-root "$std"

sed -n '/^module framer\[/,/^}/p' ../references/parametric.md > "$tmp/framer.xum"
set -- export "$tmp/framer.xum" --format sv --parametric --out "$tmp/ip"
"$x" "$@" > "$tmp/export"
"$x" "$@" --check > "$tmp/recheck"
cmp "$tmp/export" "$tmp/recheck"
test -s "$tmp/ip/params.json"
test -s "$tmp/ip/design.sv"

# Verify the two-module example independently of the chain generated above.
sed -n '/^module delay_word\[/,/^}/p' ../references/parametric.md > "$tmp/delay_word.xum"
sed -n '/^module relay\[/,/^}/p' ../references/parametric.md > "$tmp/pipeline.xum"
set -- "$tmp/pipeline.xum" --lib "$tmp/delay_word.xum"
"$x" export "$@" --format sv --parametric --require copied --out "$tmp/kit" > "$tmp/hierarchy"
grep -Fq 'module XumiCheck_copied' "$tmp/kit/checks.sv"
grep -Fq 'xumi-parameters-v2' "$tmp/kit/params.json"
cat > "$tmp/copied.jsonl" <<'JSONL'
{"inputs":{"rst":1,"d":0},"expect":{"q":0}}
{"inputs":{"rst":0,"d":32768},"expect":{"q":32768}}
{"inputs":{"rst":0,"d":0},"before":{"q":32768},"expect":{"q":0}}
JSONL
check "$tmp/pipeline.xum" --sim "$tmp/copied.jsonl" --lib "$tmp/delay_word.xum" -P N=15
if "$x" "$@" -P N=129 --emit sv >"$tmp/bad.sv" 2>"$tmp/error"; then exit 1; fi
grep -Fq 'E_CONSTRAINT' "$tmp/error"

# Keep source 1 across an empty cycle and a stalled tail. Observe the
# combinational grant on each side of the edge that transfers ownership.
sed -n '/^import std.stream$/,/^}/p' ../references/chains.md > "$tmp/grouped.xum"
cat > "$tmp/grouped.jsonl" <<'JSONL'
{"inputs":{"rst":1,"valid":0,"last":0,"take":0,"words":0},"expect":{"accepted":0,"data":0,"active":0,"tail":0}}
{"inputs":{"rst":0,"valid":2,"last":0,"take":1,"words":512},"expect":{"accepted":2,"data":2,"active":1,"tail":0}}
{"inputs":{"rst":0,"valid":1,"last":3,"take":1,"words":7},"expect":{"accepted":0,"data":0,"active":0,"tail":0}}
{"inputs":{"rst":0,"valid":3,"last":3,"take":0,"words":775},"expect":{"accepted":0,"data":3,"active":1,"tail":1}}
{"inputs":{"rst":0,"valid":3,"last":3,"take":1,"words":775},"before":{"accepted":2,"data":3,"active":1,"tail":1},"expect":{"accepted":1,"data":7,"active":1,"tail":1}}
JSONL
check "$tmp/grouped.xum" --sim "$tmp/grouped.jsonl" --library-root "$std"

# The basic check alone misses a dropped clear. Confirm that the stronger
# vector catches the intended failure before accepting the replacement.
cd pair
check counter_pair.xum --sim smoke.jsonl --lib fault/counter.xum
set -- counter_pair.xum --lib fault/counter.xum
rc=0
"$x" "$@" --sim test.jsonl --engine "$engine" >"$tmp/out" 2>"$tmp/error" || rc=$?
test "$rc" = 1
grep -Fq 'sample 4 phase=after signal=a expected=0 actual=1' "$tmp/error"
echo "Expected fault reproduced: sample 4, after, a=1 instead of 0."
"$x" trace "$@" --sim test.jsonl --mismatch "$tmp/error" --history 3 --json > "$tmp/trace"
"$x" assist "$@" --review review.json --compact > "$tmp/base"
"$x" assist "$@" --review review.json --compact --baseline "$tmp/base" \
    --replace fault/counter.xum=counter.xum --full > "$tmp/preview"
set -- mutants counter_pair.xum --lib counter.xum --plan mutants.json
rc=0
"$x" "$@" >"$tmp/report" || rc=$?
test "$rc" = 1
"$x" "$@" --replay "$tmp/report"
echo "All eight examples passed, including fault detection and the corrected preview."
