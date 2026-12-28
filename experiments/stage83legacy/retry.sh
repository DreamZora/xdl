#!/bin/sh
# Reuse only complete 75 suites from the original frozen checkout.
# Keep the first timeout untouched and repeat 46h with the same jobs and deadlines.
set -eu
test "$#" = 3 || { echo "usage: sh $0 PREVIEW RC1 WORK" >&2; exit 2; }
preview=$(realpath -e "$1")
rc=$(realpath -e "$2")
work=$(realpath -e "$3")
src="$work/library-src"
exe="$rc/dist/kit/xdl"
orc="$rc/jit/release/xdl"
test "$(git -C "$src" rev-parse HEAD)" = 67380794d95c453756cbf033dc91a3fe249012adfc59f443ba480bac567080b1
test -z "$(git -C "$src" status --porcelain)"
python3 -m experiments.stage83legacy.library "$preview" "$rc" | cmp - "$work/previous.json"
(
    cd "$src"
    export XDL="$exe" XDL_COMPILER="$exe" XDL_EDITOR_COMPILER="$exe"
    python3 - "$work" "$preview/dist/kit/xdl" "$exe" "$orc" <<'PY'
import json
from pathlib import Path
import sys

from experiments.stage75 import recheck, receipt
from experiments.stage75.__main__ import run, tools

work, baseline, compiler, orc = map(Path, sys.argv[1:])
programs = dict(baseline=baseline, compiler=compiler, orc=orc)
original, out = work/"stdlib", work/"retry"
first = (original/"stage46h.log").read_text().splitlines()[-1]
recheck.require(first == "RuntimeError: Products_A65_B65/group: Command '('vvp', 'sim')' timed out after 150 seconds"
                and not (original/"stage46h.json").exists(), "unexpected failure")
out.mkdir()
stamps = tools(programs)
suites = {}
for key in recheck.ALL:
    if key != "stage46h":
        path = "stage62flow/results.json" if key == "stage62flow" else key+".json"
        data = (original/path).read_bytes()
        suites[key] = recheck.verify(key, json.loads(data), stamps, receipt.RC)
        (out/path).parent.mkdir(exist_ok=True)
        (out/path).write_bytes(data)
suites["stage46h"] = recheck.replay("stage46h", out, programs, stamps, 4, receipt.RC)
report = run(programs, out, 4, True, receipt.RC)
report.update(short=False, fft=recheck.fft(compiler, out), suites=suites)
for name in ("fft-current.log", "fft-historical.log"):
    recheck.require((out/name).read_bytes() == (original/name).read_bytes(), "changed FFT costs")
recheck.require(tools(programs) == stamps, "wrong program")
(out/"results.json").write_bytes(receipt.encoded(report))
PY
    python3 -m experiments.stage75.receipt --compiler "$exe" --orc "$orc" \
        --package "$rc/dist/xdl-linux-x86_64.tar.gz" --run "$work/retry" > "$work/library.json"
    cmp experiments/stage75/rc.json "$work/library.json"
    test -z "$(git status --porcelain)"
)
python3 -m experiments.stage83legacy.library "$preview" "$rc" > "$work/after.json"
cmp "$work/previous.json" "$work/after.json"
echo "RC1 46h repeated under the original limit, 14 suite reports verified"
