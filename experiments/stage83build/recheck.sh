#!/bin/sh
# All inputs are local and trusted. Run from the checkout containing the release tooling.
set -eu
[ "$#" -eq 3 ] || { echo "usage: sh $0 REVISION RC1_WORK NEW_WORK" >&2; exit 2; }
rev=$(git rev-parse --verify --end-of-options "$1^{commit}")
rc1=$(cd "$2" && pwd)
mkdir "$3"
out=$(cd "$3" && pwd)
python3 -m unittest experiments.stage71kit.test_package experiments.stage72.test_kit \
    experiments.stage77.test_check experiments.stage77.test_rc experiments.stage83build.test_build
run=experiments/stage77/check.sh
one="$out/one"
two="$out/two"
sh "$run" build "$one" "$rev" > "$out/one.log" 2>&1 &
pid=$!
status=0
sh "$run" build "$two" "$rev" > "$out/two.log" 2>&1 || status=1
wait "$pid" || status=1
[ "$status" = 0 ] || { echo "build failed, inspect $out/one.log and $out/two.log" >&2; exit 1; }
python3 -m experiments.stage83build "$rev" "$one" "$two" "$rc1" > "$out/pair.json"
python3 -m experiments.stage71kit.mismatch --revision "$rev" \
    --compiler "$one/default/release/xdl" --jit "$one/jit/release/xdl" \
    --kit "$one/dist/trial.tar.gz" --receipt "$two/dist/receipt.json" \
    --old-compiler "$rc1/default/release/xdl" --old-kit "$rc1/dist/trial.tar.gz" \
    > "$out/mismatch.log"
echo "Two builds and wrong-version checks passed"
(cd "$two/tree" && sh "$run" quick "$two") > "$out/quick.log" 2>&1
python3 -m experiments.stage83build "$rev" "$one" "$two" "$rc1" --quick > "$out/results.json.tmp"
mv "$out/results.json.tmp" "$out/results.json"
echo "Smoke reports verified. See $out/results.json"
