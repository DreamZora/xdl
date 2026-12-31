#!/bin/sh
# The host prepares independent references. Each tested feature runs in xumi.
set -eu
x=$(realpath "${1:?ordinary kit}/xumi")
jit=$(realpath "${2:?static ORC kit}/xumi")
prior=$(realpath "${3:?stage 156 ordinary executable}")
out=${4:?new results directory}
group=${5:?language, review, trace or faults}
mkdir "$out"

run() {
    suite=$1; shift
    echo "$suite"
    python3 -B -m "experiments.stage$suite" "$@" >"$out/$suite.log"
}

case $group in
    language)
        run 157 "$x"
        run 158params "$x"
        run 158order.public "$jit" --jit
        run 158params.public "$jit" --typed --jit
        run 158order.drafts "$jit" --orc
        for item in 158hold.order 158hold.order.score 158hold.params; do
            run "$item" "$x"
        done
        mkdir "$out/static"
        out="$out/static"
        run 157 "$jit" --static-orc
        for item in 158hold.order 158hold.order.score 158hold.params; do
            run "$item" "$jit" --engine orc --simulation-only
        done
        ;;
    review)
        run 159 "$x" --prior "$prior"
        run 160 "$x"
        run 160.isolated "$x"
        run 164.accept "$x"
        mkdir "$out/static"
        out="$out/static"
        run 159 "$jit" --static-orc --prior "$prior"
        run 160.isolated "$jit" --static-orc
        run 164.accept "$jit" --static-orc
        ;;
    trace)
        run 161 "$x"
        run 161.rv "$x"
        bash experiments/stage162/recheck.sh "$x" >"$out/162.log"
        mkdir "$out/static"
        out="$out/static"
        run 161 "$jit"
        run 161.rv "$jit"
        bash experiments/stage162/recheck.sh "$jit" orc >"$out/162.log"
        ;;
    faults)
        yosys=$(command -v yosys)
        for item in 163 163.modes 163hold; do
            run "$item" "$x" --yosys "$yosys"
        done
        mkdir "$out/static"
        out="$out/static"
        run 163 "$jit"
        run 163hold "$jit"
        ;;
    *) echo "Unknown group: $group" >&2; exit 2 ;;
esac
