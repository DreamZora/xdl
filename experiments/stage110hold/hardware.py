"""Replay RTL and pin-identical scalarized Yosys netlists with Icarus."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.hardware import replay as single
from experiments.stage33b.__main__ import run
from experiments.stage39c import require
from experiments.stage39c.hardware import READ, bench, expected, pack


def replay(work, file, case):
    if case.params["W"] < 129 or file == "source":
        single(work, file, case)
        return

    # One bit-level event simulator may exceed the per-run budget on wide designs.
    # Replay independent runs between synchronous resets, duplicating each boundary
    # so the original pre-reset state is still checked by the preceding segment.
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv", log="compile.log")
    require(not (work / "compile.log").read_text(), "unexpected Icarus warning")
    resets = [i for i, row in enumerate(case.rows) if row["inputs"]["rst"]]
    require(resets[0] == 0, "missing initial reset")

    def segment(pair):
        start, stop = pair
        rows = case.rows[start:stop+1]
        with TemporaryDirectory(dir=work) as tmp:
            root = Path(tmp)
            (root / "pins.txt").write_text("".join(pack(case.inputs, r["inputs"]) + "\n" for r in rows))
            trace = run(root, "vvp", work / "sim").splitlines()
        want = expected(case, rows)[int(start != 0):]
        require(trace == want, (file, start, stop))
        return len(trace)

    with ThreadPoolExecutor(max_workers=4) as pool:
        count = sum(pool.map(segment, zip(resets, resets[1:] + [len(case.rows)])))
    require(count == 2*len(case.rows) - 1 + len(resets) - 1, "missing observation")


def split_view(work, top, read, prefix):
    # Split internal signal aliases only: keep ports, cells and their actual pin IDs.
    run(work, "yosys", "-qp",
        f"{read}; write_json before.json; splitnets; check -assert; "
        f"write_json after.json; write_verilog -noattr {prefix}.v")
    old, new = [json.loads((work / f"{label}.json").read_bytes())["modules"]
                for label in ("before", "after")]
    require(old.keys() == new.keys(), "changed modules")
    for name, unit in old.items():
        for part in ("ports", "cells"):
            require(unit[part] == new[name][part], (name, part))
    return Counter(c["type"] for c in old[top]["cells"].values() if c["type"] != "$scopeinfo")


def hardware(work, args, case, fmt):
    source = run(work, *args, "--emit", fmt, "--no-source-comments")
    (work / "source").write_text(source)
    (work / "tb.sv").write_text(bench(case))
    (work / "pins.txt").write_text("".join(pack(case.inputs, row["inputs"]) + "\n" for row in case.rows))
    read = READ.get(fmt, "read_rtlil source")
    raw = "source"
    if fmt == "rtlil":
        run(work, "yosys", "-qp", f"{read}; write_verilog -noattr raw.v")
        raw = "raw.v"
    elif fmt == "gates":
        split_view(work, case.top, read, "raw")
        raw = "raw.v"
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    replay(work, raw, case)
    synth = f"{read}; hierarchy -check -top {case.top}; proc; flatten; synth -flatten -noabc; check -assert"
    mapped = split_view(work, case.top, synth, "mapped")
    replay(work, "mapped.v", case)
    require(not any("LATCH" in kind for kind in mapped), "unexpected latch")
    ff = sum(n for kind, n in mapped.items() if "DFF" in kind)
    return dict(ff=ff, logic=sum(mapped.values()) - ff)
