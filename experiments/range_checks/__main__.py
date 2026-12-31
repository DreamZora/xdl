"""Compare reports against arithmetic expectations and independent pin traces."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from xumi_tools.ranges import check
from ..legacy_release import source as v1_source
from ..round2.resources.report import TARGETS, digest
from ..round3.scaling import ports
from ..round3.scaling.hardware import replay, word
from ..round3.scaling.oracle import FAULTS, scale, strip
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success

STRIP = "experiments/round3/scaling/Strip.xum"
COUNTER = "examples/counter/next.xum"
FIXED = "examples/dsp/FixedPipe.xum"
QUANT = "examples/conv/Quant.xum"
COUNT_FAULT = ("clear ? 0 : (enable ? count +% 1 : count)",
               "enable ? count +% 1 : (clear ? 0 : count)", (170, "value", 0, 1))


def equal(got, want, where):
    if got != want:
        raise ValueError(f"{where}: expected {want}, got {got}")


def verify_trace(work, cmd, io, rows, fault):
    data = work / "trace.jsonl"
    data.write_text("".join(json.dumps({"inputs": r["inputs"]}) + "\n" for r in rows))
    lines = success(invoke(work, cmd, "--sim", data.name, "--batch-size", "128")).splitlines()
    equal(json.loads(lines.pop()), dict(checked=0, samples=len(rows), status="ok", engine="interpreter"),
          "interpreter completion")
    first = None
    for i, (row, line) in enumerate(zip(rows, lines, strict=True), 1):
        actual = json.loads(line)
        equal(actual["sample"], i, "sample")
        for phase in ("before", "after"):
            pins = row[phase]
            if pins is None:
                equal(actual[phase], None, f"sample {i} {phase}")
                continue
            equal(actual[phase].keys(), pins.keys(), f"sample {i} {phase}")
            for k in io.outputs:
                if pins[k] != actual[phase][k] and first is None:
                    first = (i, phase, k, pins[k], actual[phase][k])
    expected = None
    if fault:
        i, key, want, got = fault
        expected = (i, "after", key, want, got)
    equal(first, expected, "interpreter first mismatch")
    if first:
        return i, "after", key, word(want, io.outputs[key]), word(got, io.outputs[key])


@contextmanager
def design(compiler, results, name, path, *, lib=None, params=(), trace=None, mutation=None):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = v1_source(path).read_text()
        if mutation:
            source = edit(source, *mutation[:2])
        (work / Path(path).name).write_text(source)
        cmd = [compiler, Path(path).name, *params]
        if lib:
            (work / Path(lib).name).write_bytes(v1_source(lib).read_bytes())
            cmd += ["--lib", Path(lib).name]

        def emit():
            return {t: success(invoke(work, cmd, "--emit", t)) for t in ("ir", *TARGETS)}

        products = emit()
        graph = json.loads(products["ir"])
        saved = deepcopy(graph)
        reports = {}
        results[name] = record = dict(path=path, sha256=digest(products), reports=reports,
                                      inputs=digest({path: source}))
        if lib:
            record["inputs"].update(digest({lib: v1_source(lib).read_text()}))
        if trace:
            io, rows = trace
            fault = mutation[2] if mutation else None
            if fault:
                rows = rows[:fault[0]]
            failure = verify_trace(work, cmd, io, rows, fault)
            record.update(samples=len(rows), first=failure,
                          hardware=replay(work, io, rows, products, failure))

        def probe(signal, status, bound=None, *, key=None, **kw):
            result = check(graph, signal, **kw)
            label = key or signal
            if label in reports:
                raise ValueError(f"duplicate case {label}")
            reports[label] = result
            equal(result["status"], status, f"{name}/{label} {result}")
            if bound is not None:
                equal(result["bound"], list(bound), label)
                equal(result["checked"], result["points"], label)
            if status == "unknown":
                equal("bound" in result, False, label)
            return result

        yield probe
        equal(graph, saved, "input IR modified")
        equal(emit(), products, "export changed after analysis")


def scaling(compiler, results):
    reference = [scale(p, x) for p, x in product(range(10), range(256))]
    spans = [[min(v), max(v)] for v in zip(*reference)]
    equal(spans, [[-510, 510], [-128, 128], [-128, 127]], "integer/Fraction model")
    for width in (4, 5):
        with design(compiler, results, f"strip{width}", STRIP, params=("-P", f"W={width}"),
                    trace=(ports(width, False), list(strip(width, False)))) as probe:
            common = dict(signed=True, unsigned=["phase_q"], assume={"phase_q": (0, 9)})
            probe("n", "safe", spans[0], **common)
            r = probe("rounded", "safe", spans[1], round_even=("n", 2), **common)
            equal((r["points"], r["round_even"]["ties"], r["round_even"]["max_abs_error"]),
                  (2560, 1024, [2, 4]), "complete fractional coverage")
            probe("clip", "safe", spans[2], **common)
            common["assume"] = {"phase_q": (9, 9)}
            tail = probe("rounded", "counterexample", spans[1], bits=8,
                         key="tail", round_even=("n", 2), **common)
            precision = tail["round_even"]
            equal((precision["max_actual_abs_error"], precision["max_encoded_abs_error"]),
                  ([2, 4], [1022, 4]), "precision after narrowing")
            w = tail["witness"]
            equal((w["inputs"], w["numerator"], w["exact"], w["encoded"], w["at"]["line"]),
                  ({"phase_q": 9, "sample": 127}, 510, 128, -128, 26), "tail carry")
            probe("phase_q", "safe", (0, 9), assume={"phase_q": (0, 9)}, allowed=(0, 9))
            phase = probe("phase_q", "counterexample", (0, 16), key="unconstrained")
            equal(phase["witness"]["inputs"], dict(phase_q=15, advance_in=1), "unconstrained")
            probe("advance", "counterexample", (5, (1 << width) + 4))
            r = probe("advance", "intentional_wrap" if width == 4 else "safe", (20, 20),
                      key="address15", assume={"addr": (15, 15)}, intentional_wrap=True)
            if width == 4:
                equal(r["witness"]["actual"], 4, "intentional wrap")
    for fault, signal, phase, x, expected, got in (
        ("unsigned", "n", 0, -128, -131, 125), ("upward", "rounded", 1, -3, -2, -1),
        ("truncate", "clip", 9, 127, 127, -128),
    ):
        with design(compiler, results, fault, STRIP, mutation=FAULTS[fault],
                    trace=(ports(4, False), list(strip(4, False)))) as probe:
            contract = (dict(round_even=("n", 2)) if fault == "upward"
                        else dict(allowed=(expected, expected)))
            r = probe(signal, "counterexample", (got, got), signed=True, unsigned=["phase_q"],
                      assume={"phase_q": (phase, phase), "sample": (x, x)}, **contract)
            if fault == "upward":
                equal(r["witness"]["expected"], expected, "negative tie")


def counter_trace():
    io = SimpleNamespace(name="Counter", inputs=dict(clk=1, rst=1, clear=1, enable=1),
                         outputs=dict(value=4))
    state = None
    pairs = set()
    rows = []

    def cycle(clear, enable, rst=0):
        nonlocal state
        if not rst:
            pairs.add((state["value"], clear, enable))
        value = 0 if rst or clear else (state["value"] + enable) % 16
        pins = dict(clear=clear, enable=enable, rst=rst)
        rows.append(dict(inputs=pins, before=state, after=dict(value=value)))
        state = rows[-1]["after"]

    cycle(0, 0, 1)
    for _ in range(16):
        cycle(0, 0)
        cycle(0, 1)
    for enable, old in product(range(2), range(16)):
        for _ in range(old):
            cycle(0, 1)
        cycle(1, enable)
    equal(len(pairs), 64, "counter coverage")
    return io, rows


def counters(compiler, results):
    with design(compiler, results, "counter", COUNTER, trace=counter_trace()) as probe:
        r = probe("count", "counterexample", (0, 16))
        equal((r["checked"], r["overflows"], r["witness"]["inputs"]),
              (64, 1, dict(count=15, clear=0, enable=1)), "counter witness")
        probe("count", "intentional_wrap", (0, 16), key="wrap", intentional_wrap=True)
        probe("count", "safe", (0, 0), key="clear", assume={"clear": (1, 1)}, allowed=(0, 0))
    with design(compiler, results, "wrong_priority", COUNTER, trace=counter_trace(),
                mutation=COUNT_FAULT) as probe:
        r = probe("count", "counterexample", (0, 16), assume={"clear": (1, 1)}, allowed=(0, 0))
        equal(r["witness"]["inputs"], dict(count=0, clear=1, enable=1), "priority")


def precision(compiler, results):
    with design(compiler, results, "fixed", FIXED, lib="examples/mac/Mul8.xum") as probe:
        kw = dict(signed=True, round_even=("wide", 7))
        r = probe("nearest", "counterexample", (-512, 512), **kw)
        w = r["witness"]
        equal(r["round_even"]["max_actual_abs_error"], [131071, 128], "stored ten-bit error")
        equal((r["checked"], r["overflows"], w["inputs"], w["actual"]),
              (131072, 64, {"wide": 65472}, -512), "register carry")
        for x in (65471, 65472):
            want = round(Fraction(x, 128))
            probe("nearest", "counterexample" if want > 511 else "safe", (want, want),
                  key=str(x), assume={"wide": (x, x)}, **kw)
        products = [a * b for a, b in product((-128, 127), repeat=2)]
        lo, hi = min(products) - 32768, max(products) + 32767
        probe("nearest", "safe", (round(Fraction(lo, 128)), round(Fraction(hi, 128))),
              key="mac", assume={"wide": (lo, hi)}, **kw)
        r = probe("total", "unknown", signed=True)
        equal("instance_output" in r["reason"], True, "cross-instance boundary")
    with design(compiler, results, "quant", QUANT) as probe:
        kw = dict(signed=True, unsigned=["lane"], round_even=("scaled", 8))
        r = probe("rounded", "unknown", **kw)
        equal((r["checked"], r["points"]), (0, 1 << 35), "domain guard")
        probe("rounded", "safe", (-2, -2), key="negative_tie",
              assume={"value": (-128, -128), "lane": (4, 4)}, **kw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    results = {}
    for suite in (scaling, counters, precision):
        suite(compiler, results)
    if args.json:
        record = dict(compiler_sha256=sha256(compiler.read_bytes()).hexdigest(), designs=results)
        args.json.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    print(f"{len(results)} designs, {sum(len(r['reports']) for r in results.values())} checks, "
          f"{sum('hardware' in r for r in results.values())} traces on interpreter + 4 raw/mapped outputs")


if __name__ == "__main__":
    main()
