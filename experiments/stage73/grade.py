"""Independent digital and timing oracles. Keep these outside the task packets."""
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from random import Random
import shutil
from types import SimpleNamespace

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..stage8c import bench
from ..syntax.check import packed
from ..syntax.verify_rtl import run
from . import TOP, command

WIDTHS = {"A": [1, 3, 4, 11], "B": [1, 6, 13], "C": [1, 3, 5, 13], "D": ["day", "night"]}


def arithmetic(case, width):
    limit = 1 << width
    count = 3 if case == "A" else 2
    if width <= 5:
        values = product(range(limit), repeat=count)
    else:
        rng = Random(7300 + width)
        values = list(product([0, 1, 2, limit//2, limit-2, limit-1], repeat=count))
        values.extend(tuple(rng.randrange(limit) for _ in range(count)) for _ in range(100))
    for v in values:
        if case == "A":
            a, b, c = v
            for swap in (0, 1):
                yield (dict(live=a, mirror=b, spare=c, swap=swap),
                       dict(sense=b if swap else a, check_word=c if swap else b))
        else:
            a, b = v
            yield dict(left=a, right=b), dict(center=round(Fraction(a+b, 2)))


def queue(width):
    rng = Random(73)
    buffered = []
    controls = [(1,0,0,0), (0,1,1,0), (0,0,0,0), (0,1,0,0), (0,1,1,1), (0,0,1,1)]
    for _ in range(400):
        controls.append((int(not rng.randrange(23)), rng.randrange(2), rng.randrange(2), rng.randrange(2)))
    for n, (rst, present, mark, consume) in enumerate(controls):
        data = (n*7) % (1 << width)
        if rst:
            buffered.clear()
        else:
            if buffered and consume:
                buffered.pop()
            if not buffered and present:
                buffered.append((data, mark))
        word, tag = buffered[0] if buffered else (0, 0)
        yield (dict(rst=rst, present=present, mark=mark, consume=consume, data_in=data),
               dict(space=int(not buffered or consume), valid=int(bool(buffered)), delivered=word, tagged=tag))


def beacon(reset):
    held = 0
    for pattern in product((0,1), repeat=5):
        for i, pulse in enumerate(pattern):
            held = 0 if i == 0 else held | pulse
            yield {reset: int(i == 0), "pulse": pulse}, {"alarm": held}


def timing(doc, mode):
    require(doc["sta"] == "not_run" and doc["unconstrained_io"] == []
            and doc["unconstrained_clocks"] == [], "missing constraints")
    night = mode == "night"
    clock, = doc["clocks"]
    require(clock["port"] == "clk" and clock["period_ns"] == ("16" if night else "8"), "wrong clock")
    budgets = {}
    for row in doc["io_budgets"]:
        require(row["clock"] == "clk" and row["edge"] == "rising", "wrong reference")
        budgets[row["port"]] = [str(Fraction(row[k+"_ns"])*1000) for k in ("min", "max")]
    expected = {"alarm": ["-85" if night else "-50", "160"], "pulse": ["120", "340"],
                "trip_clear": ["215", "625"] if night else ["135", "415"]}
    errors = sorted(port for port in budgets.keys() | expected.keys() if budgets.get(port) != expected.get(port))
    return budgets, errors


def hardware(work, cmd, ports, vectors, observed):
    (work/"dut.v").write_text(run(work, *cmd, "--emit", "v"))
    run(work, "yosys", "-qp", f"read_verilog dut.v; hierarchy -check -top {ports.top}; "
        f"synth -flatten -top {ports.top}; check -assert; scc -expect 0; write_json cells.json; "
        "write_verilog -noattr mapped.v")
    cells = json.loads((work/"cells.json").read_bytes())["modules"][ports.top]["cells"]
    events, expected = [], []
    for (inputs, _), row in zip(vectors, observed, strict=True):
        if "clk" in ports.inputs:
            events.extend([(dict(inputs, clk=0), None), (dict(inputs, clk=1), None)])
        else:
            events.append((inputs, None))
        expected.append(packed(ports.outputs, row["after"]))
    bench.prepare(work, ports, events)
    for file in ("dut.v", "mapped.v"):
        run(work, "iverilog", "-g2005", "-s", "tb", "-o", "tb", file, "bench.v")
        trace = run(work, "vvp", "tb").splitlines()
        require(trace.pop() == "PASS" and len(trace) == len(events), "hardware coverage")
        if "clk" in ports.inputs:
            for number in range(1, len(vectors)):
                require(trace[number*2] == packed(ports.outputs, observed[number]["before"]),
                        f"{file} pre-edge {number+1}")
            trace = trace[1::2]
        require(trace == expected, f"{file} simulation disagreed")
    return dict(cells=sum(c["type"] != "$scopeinfo" for c in cells.values()),
                registers=sum("DFF" in c["type"] for c in cells.values()))


def configuration(compiler, case, mode, root, source):
    work = root / str(mode)
    work.mkdir(parents=True)
    for file in source.glob("*.xum*"):
        shutil.copyfile(file, work/file.name)
    cmd = command(compiler, case, mode)
    ports = json.loads(run(work, *cmd, "--emit", "signature"))
    fields = {k: {name: v["width"] for name, v in ports[k].items()} for k in ("inputs", "outputs")}
    design = SimpleNamespace(top=TOP[case], **fields)
    constraints, errors = {}, []
    if case == "D":
        constraints, errors = timing(json.loads(run(work, *cmd, "--emit", "timing")), mode)
        vectors = list(beacon("trip_clear" if "trip_clear" in design.inputs else "clear_line"))
    else:
        vectors = list(queue(mode) if case == "B" else arithmetic(case, mode))
    data = "".join(json.dumps({"inputs": i}, sort_keys=True)+"\n" for i,_ in vectors)
    (work/"inputs.jsonl").write_text(data)
    text = run(work, *cmd, "--sim", "inputs.jsonl", "--batch-size", "37")
    observed = [json.loads(row) for row in text.splitlines()]
    require(observed.pop() == dict(checked=0, engine="interpreter", samples=len(vectors), status="ok"),
            "wrong sample count")
    mismatches = [n for n, ((_, expected), rec) in enumerate(zip(vectors, observed, strict=True), 1)
                  if rec["after"] != expected]
    cost = hardware(work, cmd, design, vectors, observed)
    return dict(samples=len(vectors), stimulus=digest(work/"inputs.jsonl"), trace=sha256(text.encode()).hexdigest(),
                timing=constraints, wrong=errors, mismatches=len(mismatches),
                first=mismatches[0] if mismatches else None, **cost)


def exercise(compiler, case, source, work):
    report = {str(mode): configuration(compiler, case, mode, work, source) for mode in WIDTHS[case]}
    passed = all(not r["wrong"] and not r["mismatches"] for r in report.values())
    return dict(configurations=report, passed=passed)
