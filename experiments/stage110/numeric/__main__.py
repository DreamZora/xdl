"""Check two's-complement limits and competing counter policies with an independent oracle."""
import argparse
from dataclasses import replace
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import invoke, success
from experiments.stage8a.tracking import FORMATS
from experiments.stage13.cases import Case, signed
from experiments.stage46a.hardware import measure
from experiments.stage46c.cases import bounded, modulo, width

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TRIAL = ROOT / "experiments/stage97/components/lib"
QUANTIZE = ROOT / "experiments/stage95/signed/Quantize.xdl"


def clamp(value, bits):
    limit = 1 << (bits - 1)
    return max(-limit, min(value, limit - 1))


def balance(w):
    # At large widths include both sides of the sign change and the word boundary.
    m = 1 << w
    values = range(m) if w <= 5 else [0, 1, 2, m//2-2, m//2-1, m//2, m//2+1, m-2, m-1]
    rows = []
    for a, b, extra in product(values, values, range(2)):
        x, y = signed(a, w), signed(b, w)
        u, v = a+b+extra, a-b-extra
        p, q = x+y+extra, x-y-extra
        after = dict(plus=u % m, carry=int(u >= m), plus_over=int(p != clamp(p, w)),
                     plus_unsigned=min(m-1, u), plus_signed=clamp(p, w) % m,
                     minus=v % m, borrow=int(v < 0), minus_over=int(q != clamp(q, w)),
                     minus_unsigned=max(0, v), minus_signed=clamp(q, w) % m,
                     negative=int(x < 0), absolute=abs(x), less=int(x < y),
                     lower=min(x, y) % m, upper=max(x, y) % m)
        rows.append((dict(a=a, b=b, extra=extra), after))
    return Case("balance", dict(W=w), dict(a=w, b=w, extra=1), dict(
        plus=w, carry=1, plus_over=1, plus_unsigned=w, plus_signed=w,
        minus=w, borrow=1, minus_over=1, minus_unsigned=w, minus_signed=w,
        negative=1, absolute=w, less=1, lower=w, upper=w), rows)


def quantize(w, f, n):
    unit = 1 << f
    peak = 1 << (w-1)
    if w <= 10:
        values = range(2*peak)
    else:
        limit = 1 << (n-1)
        # One LSB on either side of a tie at zero, at both clip points and near extrema.
        bases = [-limit-1, -limit, -2, -1, 0, 1, limit-1, limit, peak//unit-1]
        values = sorted({0, peak, peak+1, peak-1, 2*peak-1} | {
            (base*unit + unit//2 + d) % (2*peak) for base in bases for d in (-1, 0, 1)})
    rows = []
    for raw in values:
        exact = Fraction(signed(raw, w), unit)
        rounded = round(exact)
        final = clamp(rounded, n)
        outputs = dict(rounded=rounded % (1 << (w-f+1)), result=final % (1 << n),
                       inexact=int(exact != rounded), overflow=int(rounded != final))
        rows.append((dict(raw=raw), outputs))
    return Case("Quantize", dict(W=w, F=f, N=n), dict(raw=w),
                dict(rounded=w-f+1, result=n, inexact=1, overflow=1), rows)


def reversible(n):
    rows = []
    position = 0

    def step(rst, clear, up, down):
        nonlocal position

        def pins():
            crossed = not 0 <= position + up - down < n
            return dict(index=position, crossing=int(not clear and crossed))

        before = pins()
        position = 0 if rst or clear else (position + up - down) % n
        rows.append((dict(rst=rst, clear=clear, up=up, down=down), pins(), before))

    # Preload each reachable index before all control words, including reset collisions.
    for start, controls in product(range(n), product(range(2), repeat=4)):
        step(1, 0, 0, 0)
        for _ in range(start):
            step(0, 0, 1, 0)
        step(*controls)
    return Case("reversible", dict(N=n), dict(clk=1, rst=1, clear=1, up=1, down=1),
                dict(index=width(n-1), crossing=1), rows, width(n-1))


def plans():
    for w in (1, 3, 5, 17, 65, 129):
        yield balance(w), HERE / "balance.xdl", TRIAL
    for params in [(2, 1, 1), (5, 1, 4), (6, 2, 3), (10, 3, 7), (34, 8, 13), (129, 3, 64)]:
        yield quantize(*params), QUANTIZE, ROOT / "stdlib"
    for n in (1, 2, 5, 8, 17):
        yield reversible(n), HERE / "reversible.xdl", None
        yield replace(modulo(n), name="modulo"), TRIAL / "trial/modulo.xdl", None
        if n > 1:
            yield replace(bounded(n-1), name="bounded_counter"), TRIAL / "trial/bounded_counter.xdl", None


# Mutate only the temporary source. Every fault must pass elaboration.
FAULTS = {
    "balance_W3": [
        ("add.signed_sat", "add.unsigned_sat"),
        ("sub.signed_sat", "sub.unsigned_sat"),
        ("carry_in = extra", "carry_in = 0"),
        ("borrow_in = extra", "borrow_in = 0"),
        ("mag.magnitude", "a"),
        ("order.less", "a < b"),
    ],
    "Quantize_W10_F3_N7": [
        ("sat.saturated", "sat.low_bits"),
        ("data_in = rnd.rounded", "data_in = slice(sar(raw, F), W - F, 0)"),
    ],
    "reversible_N5": [
        ("up & !down", "up"),
        ("lower ? N - 1", "lower ? 0"),
        ("clear ? 0", "clear ? position"),
    ],
}

REJECTIONS = {
    "balance_W3": [("W=0", "5:16: E_PARAM")],
    "Quantize_W10_F3_N7": [("F=10", "6:3: E_CONSTRAINT"), ("N=9", "6:15: E_CONSTRAINT")],
    "reversible_N5": [("N=0", "3:19: E_PARAM")],
}


def exercise(work, exe, case, path, library):
    code = path.read_text()
    top = work / path.name
    top.write_text(code)
    cmd = [exe, path.name]
    if library:
        cmd += ["--library-root", library]
    for binding, reason in REJECTIONS.get(case.key, []):
        invalid = invoke(work, cmd, "-P", binding, "--emit", "sv")
        require(invalid.returncode == 1 and not invalid.stdout and
                invalid.stderr.startswith(f"{path.name}:{reason}:"), invalid.stderr)
    for key, value in case.params.items():
        cmd += ["-P", f"{key}={value}"]

    def run(*args):
        proc = invoke(work, cmd, *args, timeout=60)
        if case.name != "Quantize":
            return success(proc)
        warnings = proc.stderr.splitlines()
        require(len(warnings) == (1 if case.params["W"] in (10, 34) else 2) and
                all("NOTICE N_UNVERIFIED_PARAMS: std.numeric." in s for s in warnings),
                proc.stderr)
        require(proc.returncode == 0, proc.stderr)
        return proc.stdout

    (work / "vectors.jsonl").write_text(vectors_text(case))
    verify_trace(case, run("--sim", "vectors.jsonl"))
    mapping = json.loads(run("--emit", "map"))["definitions"]
    graph = {k: {i: v["definition"] for i, v in unit["instances"].items()}
             for k, unit in mapping.items()}
    if library:
        expected = ({"add_carry", "sub_borrow", "signed_order", "magnitude"}
                    if case.name == "balance" else {"round_even", "narrow"})
        sources = {Path(v["source"]) for k, v in mapping.items() if k != case.name}
        folder = library / ("trial" if case.name == "balance" else "std")
        require(sources == {folder / f"{name}.xdl" for name in expected}, sources)
    costs = {}
    for target in FORMATS:
        text = run("--emit", target)
        costs[target] = measure(work, case, graph, target, text, None)
        expected_bits = 0 if case.params.get("N") == 1 else case.state_bits
        require(costs[target]["flops"] == expected_bits, (case.key, target, costs[target]))

    failures = []
    for old, new in FAULTS.get(case.key, []):
        top.write_text(edit(code, old, new))
        proc = invoke(work, cmd, "--sim", "vectors.jsonl")
        fault = re.search(r"E_MISMATCH: (sample (\d+) phase=\w+ signal=\w+ expected=\d+ actual=\d+)",
                          proc.stderr)
        require(proc.returncode == 1 and fault, (case.key, old, proc.stderr))
        require(len(proc.stdout.splitlines()) == int(fault[2])-1, (case.key, old))
        failures.append({"replace": old, "with": new, "difference": fault[1]})
    if failures:
        top.write_text(code)
        verify_trace(case, run("--sim", "vectors.jsonl"))
    return dict(samples=len(case.vectors), costs=costs, mutations=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    report = {}
    for case, path, lib in plans():
        with TemporaryDirectory() as temp:
            report[case.key] = exercise(Path(temp), exe, case, path, lib)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
