"""Replay two byte-enable monitors against all binary completions of each sample."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ...stage78lang.replay import bench, interpreter, require, word
from ...stage92.mask.replay import FORMATS, gate_cost, simulate
from ...stage97.components import LIB as FIXED, compile_xumi

HERE = Path(__file__).resolve().parent
GENERATED = HERE / "lib"


def patterns(w):
    if w <= 8:
        return ["".join(row) for row in product("01x", repeat=w)]
    full = (1 << w) - 1
    rng = Random(110 * w)
    values = {0, full, int(("01" * w)[:w], 2)}
    for pos in range(w):
        values.update((1 << pos, full ^ (1 << pos), (1 << pos) | 1))
    values.update(rng.getrandbits(w) for _ in range(96))
    rows = [word(n, w) for n in sorted(values)]
    for pos in range(w):
        for base in (0, full, 1, 1 << (w - 1)):
            digits = word(base, w)
            rows.append(digits[:pos] + "x" + digits[pos+1:])
    return list(dict.fromkeys(rows))


def answers(bits):
    """Count by enumerating active indices instead of shifting or adding subtrees."""
    active = [i for i, b in enumerate(bits[::-1]) if b == "1"]
    n = len(active)
    w = len(bits)
    return dict(active=n, parity=n % 2, leading=w - 1 - active[-1] if n else w,
                trailing=active[0] if n else w, single=int(n == 1), multiple=int(n > 1),
                number=active[0] if n == 1 else 0)


def oracle(bits, widths):
    options = product(*("01" if b == "x" else b for b in bits))
    truth = [answers(value) for value in options]
    result = {}
    for pin, width in widths.items():
        choices = [word(v[pin], width) for v in truth]
        result[pin] = "".join(col[0] if len(set(col)) == 1 else "x" for col in zip(*choices))
    return result


def check(rows, trace, stage):
    lost = Counter()
    for (bits, expected), got in zip(rows, trace, strict=True):
        for pin, answer in expected.items():
            for a, b in zip(answer, got[pin], strict=True):
                if a != b:
                    require(b == "x" and "x" in bits, (stage, pin, bits, answer, got[pin]))
                    lost[pin] += 1
    require(not lost.keys() & {"single", "multiple", "parity"}, (stage, lost))
    return dict(lost)


def component_costs(work, exe, root, w):
    """Keep shared logic in the full monitor distinct from each leaf in isolation."""
    key = "trial" if root == FIXED else "counts"
    k = w.bit_length()
    outputs = {
        "pop_count": dict(count=k),
        "zero_count": dict(leading=k, trailing=k),
        "one_hot_encode": dict(index=max(1, (w - 1).bit_length()), valid=1, multiple=1),
    }
    result = {}
    for component, pins in outputs.items():
        param, pin = ("N", "one_hot") if component == "one_hot_encode" else ("W", "data_in")
        fields = [f"in {pin}: uint[{w}]"]
        for name, width in pins.items():
            kind = "bit" if name in ("valid", "multiple") else f"uint[{width}]"
            fields.append(f"out {name}: {kind}")
        lines = [f"import {key}.coding", "module top(" + ", ".join(fields) + ") {",
                 f"    inst test = coding.{component}[{param} = {w}]({pin} = {pin})"]
        lines.extend(f"    drive {p} = test.{p}" for p in pins)
        (work / "top.xum").write_text("\n".join(lines) + "\n}\n")
        cmd = [exe, "top.xum", "--library-root", root]
        if root == FIXED and w > 64:
            compile_xumi(work, *cmd, "--emit", "sv", error="E_CONSTRAINT")
            result[component] = "E_CONSTRAINT"
        else:
            result[component], _ = gate_cost(work, cmd, "top", "sv", {pin: w}, pins)
    return result


def run(work, exe, width, rows, pins, root):
    name = "lane_audit"
    src = (HERE / "lane_audit.xum").read_text()
    if root == FIXED:
        src = src.replace("counts.coding", "trial.coding")
    (work / "lane_audit.xum").write_text(src)
    flags = ["--library-root", root, "-P", f"W={width}"]
    cmd = [exe, "lane_audit.xum", *flags]
    separate = component_costs(work, exe, root, width)
    if root == FIXED and width > 64:
        err = compile_xumi(work, *cmd, "--emit", "sv", error="E_CONSTRAINT")
        return {"component_sv": separate, "rejected": err.splitlines()[0].split("E_CONSTRAINT:")[-1].strip()}
    cold = [exe, HERE / "cold.xum", "--lib", "lane_audit.xum", *flags]
    events = []
    for bits, expected in rows:
        value = int(bits.replace("x", "0"), 2)
        mask = value ^ int(bits.replace("x", "1"), 2)
        events.append((dict(clk=0, rst=0, value=value, mask=mask), expected))
    observed = interpreter(work, cold, pins, events)
    losses = {"interpreter": check(rows, observed, "interpreter")}
    (work / "rows.txt").write_text("".join(bits + "\n" for bits, _ in rows))
    (work / "bench.v").write_text(bench(dict(lanes=width), pins, name, len(rows)))
    costs = {}
    for fmt in FORMATS:
        cost, sources = gate_cost(work, cmd, name, fmt, dict(lanes=width), pins)
        require(not cost["flops"], cost)
        costs[fmt] = cost
        for stage, source in zip(["raw", "mapped"], sources, strict=True):
            path = fmt + "." + stage
            lines = simulate(work, source, name)
            trace = [dict(zip(pins, line.split(), strict=True)) for line in lines]
            losses[path] = check(rows, trace, path)
    return dict(component_sv=separate, area=costs, conservative_bits=losses)


def report(exe):
    for w in (1, 5, 8, 17, 64, 65, 129):
        k = w.bit_length()
        pins = dict(active=k, parity=1, leading=k, trailing=k, single=1,
                    multiple=1, number=max(1, (w - 1).bit_length()))
        rows = [(bits, oracle(bits, pins)) for bits in patterns(w)]
        entry = dict(width=w, rows=len(rows), unknown=sum("x" in b for b, _ in rows))
        for key, root in [("fixed", FIXED), ("generated", GENERATED)]:
            with TemporaryDirectory() as folder:
                entry[key] = run(Path(folder), exe, w, rows, pins, root)
        yield entry


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    for record in report(args.compiler.resolve(strict=True)):
        print(json.dumps(record, sort_keys=True), flush=True)
