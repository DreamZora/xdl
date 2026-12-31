"""A fixed clock-level trace across timing declarations and all four outputs."""
from collections import Counter
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

from experiments.stage7d.measure import digest
from experiments.stage8c import bench
from experiments.stage8c.hardware import FILES
from experiments.stage61cdc.__main__ import replay
from experiments.syntax.verify_rtl import check_language, run, yosys_read
from xumi_tools.coverage import require
from .oracle import trace

HERE = Path(__file__).resolve().parent
DUT = SimpleNamespace(top="FaultLog", inputs=dict(sense=1, display=1, clear_n=1, blank=1, fault=1, erase=1),
                      outputs=dict(latched=1, alarm=1))
PROJECT = ["FaultLog.xum", "--lib", "Indicator.xum", "--timing", "board.xumt"]


def logic(work, command, fmt, expected):
    name = FILES[fmt]
    run(work, *command, "--emit", fmt, "-o", name)
    if fmt in ("rtlil", "gates"):
        load = f"read_rtlil {name}"
        raw = "raw.v"
    else:
        check_language(work, fmt)
        load = f"{yosys_read(fmt)}; proc"
        raw = name
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top FaultLog; check -assert; "
        "write_verilog -noattr raw.v; synth -top FaultLog -flatten; check -assert; scc -expect 0; "
        "write_json net.json; write_verilog -noattr synth.v")
    replay(work, raw, expected)
    replay(work, "synth.v", expected)
    cells = json.loads((work/"net.json").read_bytes())["modules"]["FaultLog"]["cells"]
    counts = Counter(v["type"] for v in cells.values() if v["type"] != "$scopeinfo")
    require(sum(n for k, n in counts.items() if "DFF" in k) == 3, counts)
    return dict(source=digest(work/name), synthesized=digest(work/"synth.v"), cells=counts)


def simulate(work, compiler, candidate, fault=None):
    work.mkdir()
    for source in ("FaultLog.xum", "Indicator.xum", "board.xumt"):
        shutil.copyfile(HERE/source, work/source)
    command = [compiler, *PROJECT]
    if candidate:
        shutil.copyfile(HERE/"resets.xumt", work/"resets.xumt")
        command.extend(["--timing", "resets.xumt"])
    if fault:
        edits = {"priority": [("Indicator.xum", "trip | (active & !dismiss)", "(trip | active) & !dismiss")],
                 "polarity": [("FaultLog.xum", "low(clear_n)", "high(clear_n)"),
                              ("Indicator.xum", "low(init_n)", "high(init_n)")]}
        for name, old, new in edits[fault]:
            source = (work/name).read_text()
            require(source.count(old) == 1, old)
            (work/name).write_text(source.replace(old, new))
    events = list(trace())
    bench.prepare(work, DUT, events)
    (work/"rows").write_text("".join(json.dumps(dict(inputs=p))+"\n" for p, _ in events))
    logs = run(work, *command, "--events", "rows", "--known-bits", "--batch-size", "31").splitlines()
    require(json.loads(logs.pop()) == dict(checked=0, engine="interpreter", events=len(events), status="ok"),
            "incorrect event count or engine")
    observed, errors = [], []
    for n, ((_, expected), line) in enumerate(zip(events, logs, strict=True), 1):
        row = json.loads(line)
        raw = row["after"]
        require(row["event"] == n and raw.keys() == DUT.outputs.keys(), row)
        actual = {key: int(o["value"]) if o["known"] else None for key, o in raw.items()}
        if actual != expected:
            errors.append(dict(event=n, actual=actual, expected=expected))
        observed.append("".join("x" if actual[k] is None else str(actual[k]) for k in DUT.outputs))
    first = errors[0] if errors else None
    require((first["event"] if first else None) == {None: None, "priority": 5, "polarity": 2}[fault], first)
    outputs = {fmt: logic(work, command, fmt, observed) for fmt in FILES}
    run(work, *command, "--emit", "ir", "-o", "ir")
    return dict(events=len(events), stimulus=digest(work/"events.bin"), ir=digest(work/"ir"),
                first=first, errors=len(errors), outputs=outputs)
