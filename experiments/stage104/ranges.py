"""Check old and typed IR with the same range tool; optionally replay signed ORC cases."""

import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage95.signed import orc, tools
from xumi_tools.ranges import check


def bounds(base, candidate):
    def product(compiler, variant):
        path = tools.HERE / variant / "multiply.xum"
        result = subprocess.run([compiler, path, "--emit", "ir"], text=True,
                                capture_output=True, check=True, timeout=15)
        return json.loads(result.stdout)

    old = product(base, "plain")
    tools.expect(old["format"], "xumi-ir-v1")
    tools.expect(product(candidate, "plain"), old)
    signed = product(candidate, "typed")
    tools.expect(signed["format"], "xumi-ir-v2")
    # Compare identical operand encodings. Neither arithmetic convention
    # may silently replace the other in an existing project.
    exact = [x * y for x in range(-4, 4) for y in range(-2, 2)]
    raw = [n % 32 for n in exact]
    for graph, values, low, high in ((old, raw, 0, 15), (signed, exact, -8, 7)):
        report = check(graph, "result", bits=4)
        tools.expect(report["bound"], [min(values), max(values)])
        tools.expect(report["checked"], len(values))
        tools.expect(report["overflows"], sum(not low <= n <= high for n in values))
    tools.EXE = candidate
    tools.bounds()
    print("v1/v2 product, widening, wrapping and signed order verified")


def replay(jit):
    orc.JIT = jit
    for w in (1, 3, 17, 65, 129):
        orc.replay("Control", {"W": w}, orc.control(w)[2], unsupported=w > 128)
    for key, params in orc.MAC.items():
        orc.replay("Trial", dict(zip("WSL", params)), list(orc.cases(key)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--orc", type=Path)
    args = parser.parse_args()
    bounds(args.base.resolve(strict=True), args.candidate.resolve(strict=True))
    if args.orc:
        replay(args.orc.resolve(strict=True))
