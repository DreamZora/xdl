#!/bin/sh
# Stage-specific independent judges run on the host, not in the compiler sandbox.
set -eu
x=$(realpath "${1:?path to the unpacked compiler}")
jit=$(realpath "${2:?path to the unpacked static ORC build}")
out=${3:?new output directory}
std=$(dirname "$x")/stdlib
mkdir "$out"

# Some projects use a relative root beside the fixture. Check the actual
# sources before accepting that layout as an equivalent installation.
for root in "$std" "$(dirname "$jit")/stdlib"; do
    diff -r stdlib/std "$root/std"
    cmp stdlib/catalog.toml "$root/catalog.toml"
done
"$x" --version
"$jit" --version
run() {
    suite=$1; shift
    echo "stage$suite"
    python3 -B -m "experiments.stage$suite" "$x" "$@" >"$out/$suite.json"
}
run 166.check --jit "$jit"
run 167.check --jit "$jit"
run 168 --jit "$jit" --stdlib "$std"
python3 -B -m experiments.stage168.hold "$x" "$jit" >"$out/168.hold.jsonl"
run 169.frame --jit "$jit"
run 169.response --jit "$jit"
run 170 --jit "$jit"
run 171 --jit "$jit"
run 172.system --jit "$jit"
run 172.diagnostics --jit "$jit"
