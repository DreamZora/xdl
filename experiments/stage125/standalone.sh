#!/bin/sh
# Host-side acceptance only. Inside each empty namespace the only program is xumi.
set -eu
exe=${1:?expected a static xumi with ORC}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
src=examples/sampling
mkdir "$work/input"
mkdir "$work/input/typed"
cp "$src/typed/"*.xum "$work/input/typed/"
cp "$src/samples.xum" "$src/slot.xum" "$src/short.jsonl" "$work/input/"
cp stdlib/catalog.toml "$work/input/"
cp -R stdlib/std "$work/input/"
sed 's/Grid\[ROWS, COLS\]/Grid[COLS, ROWS]/' "$src/typed/pick.xum" >"$work/input/swapped.xum"

run() {
    bwrap --unshare-all --die-with-parent --clearenv --ro-bind "$exe" /xumi \
        --ro-bind "$work/input" /design --chdir /design /xumi "$@"
}
reject() {
    code=$1
    shift
    if run "$@" >"$work/out" 2>"$work/error"; then
        echo "expected $code" >&2
        exit 1
    else
        test "$?" = 1
    fi
    test ! -s "$work/out"
    grep -q "$code" "$work/error"
}

run catalog list --catalog catalog.toml >"$work/list"
grep -q '^std.memory (memory)  multi_read$' "$work/list"
run catalog show std.queues.fifo --library-root . -P W=17 >"$work/show"
grep -Fq 'data_in: uint[17]' "$work/show"
run catalog select std.flow --library-root . --json >"$work/select"
grep -Fq 'std.flow=std/flow.xum' "$work/select"
reject E_VISIBILITY catalog show std.memory.read_copy --library-root .
reject E_CATALOG catalog list --std
reject E_SIGNATURE catalog show std.stream.fifo --library-root .
reject E_SIGNATURE catalog show std.stream.fifo --library-root . --type 'T=uint[1048577]'
reject E_VISIBILITY catalog show std.stream.fifo_cell --std --library-root .
reject E_VISIBILITY catalog show std.stream.cut_stage --std --library-root .
run catalog show std.stream.fifo --library-root . --type 'T=sint[17]' -P D=5 >"$work/typed"
grep -Fq 'src_data: sint[17]' "$work/typed"
grep -Fq 'dst_data: sint[17]' "$work/typed"
grep -Fq 'used: uint[3]' "$work/typed"
run catalog check --std --library-root . >"$work/check"
grep -Fx 'Checked 40 public signatures in 7 libraries (55 files)' "$work/check"
for name in arbitrate broadcast crossing cut fifo gather group_arbiter join_many merge pipeline \
            ram_fifo reorder repack route scatter slot; do
    grep -Fx "  std.stream.$name  sample T=uint[8]" "$work/check"
done
run catalog show demo.samples.readout --library demo.samples=samples.xum >"$work/member"
grep -Fq 'request.words: Grid[2,3]: sint[4]' "$work/member"
reject E_TYPE typed/readout.xum --lib slot.xum --lib swapped.xum --emit sv
grep -Fq 'Grid' "$work/error"
for format in v sv rtlil gates; do
    run typed/readout.xum --lib slot.xum --lib typed/pick.xum --emit "$format" >"$work/$format"
    grep -Fq 'request_words' "$work/$format"
done
for engine in interpreter orc; do
    run typed/readout.xum --lib slot.xum --lib typed/pick.xum --sim short.jsonl --engine "$engine" >"$work/trace"
    tail -1 "$work/trace" | grep -F "\"checked\":9,\"engine\":\"$engine\""
done
