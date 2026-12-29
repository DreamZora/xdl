"""Check unknown distance bits against all binary completions, including misses."""
from collections import Counter
from itertools import product

from experiments.stage78lang.replay import bench, interpreter, require, word
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from . import HERE, LIB, source
from .vectors import field_patch


def cases(outputs):
    _, expected = field_patch(3, 2, 3)
    for distance in product("01x", repeat=3):
        mask = int("".join("1" if c == "x" else "0" for c in distance), 2)
        offset = int("".join(distance).replace("x", "0"), 2)
        possible = [i for i in range(8) if i & ~mask == offset]
        for value, mode, patch in product(range(8), range(2), range(4)):
            vals = [expected(value, i, mode, patch) for i in possible]
            pins = dict(value=value, distance=offset, signed_mode=mode, patch=patch,
                        clk=0, rst=0, unknown=mask)
            oracle = {}
            for pin, w in outputs.items():
                bits = [word(v[pin], w) for v in vals]
                oracle[pin] = "".join(b[0] if len(set(b)) == 1 else "x" for b in zip(*bits))
            yield "".join(distance), pins, oracle


def compare(rows, trace):
    lost = Counter()
    first = {}
    for (distance, pins, oracle), actual in zip(rows, trace, strict=True):
        require(set(actual) == set(oracle), (pins, actual))
        for pin, ideal in oracle.items():
            for expected, observed in zip(ideal, actual[pin], strict=True):
                if observed != expected:
                    require(observed == "x" and "x" in distance, (distance, pins, pin, ideal, actual))
                    lost[pin] += 1
                    first.setdefault(pin, dict(distance=distance, value=pins["value"],
                                               signed_mode=pins["signed_mode"], patch=pins["patch"],
                                               ideal=ideal, observed=actual[pin]))
    return dict(conservative=lost, first=first)


def check(work, compiler):
    inputs, _ = field_patch(3, 2, 3)
    outputs = dict(short_l=3, short_r=3, full_l=3, full_r=3, aligned=1,
                   to_left=3, to_right=3, valid=1, old=2, updated=3)
    rows = list(cases(outputs))
    source_rows = [(pins, oracle) for _, pins, oracle in rows]
    data = ["".join(distance if name == "distance" else word(pins[name], width)
                    for name, width in inputs.items()) for distance, pins, _ in rows]
    (work / "rows.txt").write_text("\n".join(data) + "\n")
    result = dict(samples=len(rows), unknown=sum("x" in r[0] for r in rows))
    for name, keep in [("direct", []), ("combined", ["shift", "wide_shift", "rotate", "window"]),
                       ("narrow", [])]:
        top = "narrow_path" if name == "narrow" else "field_patch"
        text = (HERE / "narrow_path.xdl").read_text() if name == "narrow" else source(top, keep)
        dut = top + ".xdl"
        (work / dut).write_text(text)
        (work / "cold.xdl").write_text((HERE / "cold.xdl").read_text().replace("field_patch", top))
        extra = ["--library-root", LIB] if keep else []
        cmd = [compiler, "cold.xdl", "--lib", dut, *extra]
        trace = interpreter(work, cmd, outputs, source_rows)
        checks = {"interpreter": compare(rows, trace)}
        (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
        cmd = [compiler, dut, "-P", "W=3", "-P", "N=2", "-P", "K=3", *extra]
        for fmt in FORMATS:
            _, files = gate_cost(work, cmd, top, fmt, inputs, outputs)
            for stage, file in zip(("raw", "mapped"), files, strict=True):
                lines = simulate(work, file, top)
                trace = [dict(zip(outputs, line.split(), strict=True)) for line in lines]
                checks[f"{fmt}.{stage}"] = compare(rows, trace)
        if name == "narrow":
            for path, observation in checks.items():
                require(not ({"aligned", "valid"} & observation["conservative"].keys()),
                        (path, observation))
        # Group equal summaries without discarding path identities.
        summary = []
        for path, observation in checks.items():
            group = next((x for x in summary if x["result"] == observation), None)
            if group is None:
                group = dict(paths=[], result=observation)
                summary.append(group)
            group["paths"].append(path)
        result[name] = summary
    return result
