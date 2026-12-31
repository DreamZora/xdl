"""Replay source faults without using simulator or HDL output as a reference."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage5.runner import edit
from ...stage7a.runner import check_hierarchy, invoke, success
from ...stage7d.measure import version
from ...stage8b.hardware.runner import TARGETS
from ...stage8b.simulation.runner import events
from ...stage8b.simulation.trace import implicit, samples
from . import COUNTS, LEAF, MANUAL, MODES, RAM, Group
from .hardware import replay
from .oracle import rows

FAULTS = {
    "read_new": ("read_old", "read_new", 11, "after", "lanes", 0x302010, 0x302055),
    "tap_swap": ("1 ? b1.q", "1 ? b2.q", 11, "after", "tap", 32, 48),
    "drop_write": ("we & (wb == 0)", "we & (wb == 0) & !re", 13, "after", "tap", 85, 16),
    "invalid_read": ("? b2.q : 0", "? b2.q : b0.q", 14, "before", "tap", 0, 85),
    "invalid_write": ("we & (wb == 0)", "we & ((wb == 0) | (wb == 3))", 15, "after", "tap", 85, 254),
}


def digest(text):
    return sha256(text.encode()).hexdigest()


def design(group, fault):
    source = group.source()
    ram = RAM.read_text()
    if not fault:
        return source, ram, None
    old, new, sample, phase, pin, want, got = FAULTS[fault]
    if fault == "read_new":
        ram = edit(ram, old, new)
    else:
        source = edit(source, old, new)
    width = group.ports[1][pin]
    return source, ram, (sample, phase, pin, f"{want:0{width}b}", f"{got:0{width}b}")


def trace(work, cmd, group, source, ram, fault):
    ir, net = [json.loads(success(invoke(work, cmd, "--emit", t))) for t in ("ir", "netmap")]
    for obj in ir, net:
        check_hierarchy(obj["definitions"], group.topology)
    paths = {"Banks": "Banks"} | {f"Banks.b{i}": LEAF for i in range(group.n)}
    if net["paths"] != paths or net["sources"] != {"Banks.xum": digest(source), "ram.xum": digest(ram)}:
        raise ValueError("untraceable instance path or source file")
    cells = ir["definitions"][LEAF]["memories"]
    cell = cells["cells"]
    mode = "read_new" if fault == "read_new" else "read_old"
    if (set(cells) != {"cells"} or cell["width"] != 8 or cell["depth"] != 3
            or cell["read"]["mode"] != mode or cell["read"]["latency"] != 1
            or cell["at"]["line"] != 9 or cell["read"]["at"]["line"] != 10
            or cell["write"]["at"]["line"] != 11):
        raise ValueError("unexpected source RAM")
    lines = {}
    for name, inst in net["definitions"]["Banks"]["instances"].items():
        at = inst["source"]["line"]
        if (f"inst {name} =" not in source.splitlines()[at-1]
                or inst["pins"]["we"]["source"]["line"] != at+1):
            raise ValueError(f"missing connection to {name}")
        lines[name] = at
    return lines, net["outputs"]


def rejected(work, cmd):
    src = MANUAL.read_text()
    ram = RAM.read_text()
    cases = {
        "second_read": (src, edit(ram, "        write", "        port extra = read_now(cells, raddr)\n        write"),
                        "ram.xum:11:22: E_RAM: duplicate read port for cells", "Banks.b0 called from Banks.xum:8:14"),
        "signal_parameter": (edit(src, "b0 = Ram[W = 8", "b0 = Ram[W = wdata"), ram,
                             "Banks.xum:8:27: E_CONST: b0.W requires an elaboration constant", "Banks.b0"),
    }
    messages = {}
    for name, (top, leaf, error, hint) in cases.items():
        (work / "Banks.xum").write_text(top)
        (work / "ram.xum").write_text(leaf)
        for target in ("ir", *TARGETS):
            p = invoke(work, cmd, "--emit", target)
            if p.returncode != 1 or p.stdout or not p.stderr.startswith(error) or hint not in p.stderr:
                raise ValueError(f"{target} expected {error}, got {p.stderr[:300]}")
        messages[name] = error
    return messages


def verify(work, cmd, group, fault, quick, orc):
    source, ram, expected = design(group, fault)
    (work / "Banks.xum").write_text(source)
    (work / "ram.xum").write_text(ram)
    lines, outputs = trace(work, cmd, group, source, ram, fault)
    vector = rows(group)
    widths = group.ports[1]
    events(work, cmd, vector, widths, expected=expected)
    if not fault:
        (work / "samples.jsonl").write_text(samples(vector))
        args = ["--sim", "samples.jsonl", "--batch-size", "31"]
        implicit(vector, widths, success(invoke(work, cmd, *args)))
        if orc:
            r = invoke(work, [orc, *cmd[1:]], *args, "--engine", "orc")
            message = "E_TARGET: LLVM ORC does not support memory cells"
            if r.returncode != 1 or r.stdout or message not in r.stderr:
                raise ValueError(f"expected {message}, got {r.stderr[:300]}")
    hardware = {}
    if not quick:
        for target in TARGETS:
            text = success(invoke(work, cmd, "--emit", target))
            if digest(text) != outputs[target]["sha256"]:
                raise ValueError(f"netmap mismatch for {target}")
            try:
                cost = replay(work, group, target, text, vector, expected)
            except Exception as exc:
                raise RuntimeError(f"{fault or group.name} {target}: {exc}") from exc
            hardware[target] = dict(**outputs[target], **cost)
    return dict(n=group.n, mode=group.mode, samples=len(vector), source_lines=len(source.splitlines()),
                instances=lines, first_difference=expected, source_sha256=digest(source),
                ram_sha256=digest(ram), vectors_sha256=digest(json.dumps(vector, sort_keys=True)),
                hardware=hardware)


def run(binary, quick, orc):
    if Group(3, "chain").source().encode() != MANUAL.read_bytes():
        raise ValueError("three-bank expansion differs from manual.xum")
    report = dict(baseline="be5cfb157fbe", protocol="fc39b75", orc="E_TARGET" if orc else "unchecked",
                  hardware=not quick, configs={}, faults={})
    if not quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                               vvp=version("vvp", "-V"))
    with TemporaryDirectory(prefix="xumi-round2-banks-") as tmp:
        work = Path(tmp)
        cmd = [binary, "Banks.xum", "--lib", "ram.xum"]
        report["rejected"] = rejected(work, cmd)
        for n, mode in product(COUNTS, MODES):
            g = Group(n, mode)
            report["configs"][g.name] = verify(work, cmd, g, None, quick, orc)
        for fault in FAULTS:
            report["faults"][fault] = verify(work, cmd, Group(3, "chain"), fault, quick, None)
    return report
