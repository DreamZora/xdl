"""Run APB endpoint tests and compose the AXI4-Lite bridge with each target."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.interconnect.generate import instance, ports
from experiments.interconnect.model import MASTER
from experiments.mcu import basic, bridge
from experiments.mcu.generate import APB, REPLY
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit, pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate

from . import bridge_case, stalled, truth

HERE = Path(__file__).resolve().parent
AXI = HERE.parent / "axi_lite"
XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()
LIB = HERE / "lib"
V2 = HERE / "v2"


def replay(work, cmd, rows):
    case = SimpleNamespace(vectors=rows)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    verify_trace(case, call(work, *cmd, "--sim", "vectors.jsonl"))
    return len(rows)


def hardware(work, cmd, top, inputs, outputs, rows):
    inputs = dict(clk=1, **inputs)
    (work / "rows.txt").write_text("".join("".join(pack(p, inputs)) + "\n" for p, _, _ in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    expected = [pack(obs, outputs) for i, (_, after, before) in enumerate(rows)
                for obs in ((before, after) if i else (after,))]
    costs = {}
    for fmt in FORMATS:
        costs[fmt], sources = gate_cost(work, cmd, top, fmt, inputs, outputs)
        for src in sources:
            for n, (want, got) in enumerate(zip(expected, simulate(work, src, top), strict=True)):
                require(want == got.split(), (top, fmt, src, n, want, got))
    return costs


def versions(work, top, rows):
    base = [XUMI, HERE / (top + ".xum")]
    first = [*base, "--library-root", LIB]
    second = [*base, "--library-root", V2]
    for cmd, code in ((base, "E_IMPORT"), ([*first, "--library-root", V2], "E_LIBRARY")):
        require(code in call(work, *cmd, "--emit", "ir", fails=True), (top, code))
    old = call(work, *first, "--emit", "netmap")
    (work / "prior.json").write_text(old)
    require("E_STALE_MAP" in call(work, *second, "--verify-map", "prior.json", fails=True), top)

    (work / "new.json").write_text(call(work, *second, "--emit", "netmap"))
    for cmd, root in ((second, V2), (first, LIB)):
        files = json.loads(call(work, *cmd, "--emit", "sources"))["files"]
        selected, = (f for f in files if f["name"] == "endpoint")
        require(selected["path"] == str(root / "io/endpoint.xum") and selected["key"] == "io.apb", top)
        replay(work, cmd, rows)
    require("E_STALE_MAP" in call(work, *first, "--verify-map", "new.json", fails=True), top)
    call(work, *first, "--verify-map", "prior.json")
    require(old == call(work, *first, "--emit", "netmap"), top)


def mutations(work, top, rows):
    # Setup missing, command changed in a wait and two accesses without a new setup.
    protocol_errors = {}
    for label, n, key, code in (("missing", 1, "penable", "access without setup"),
                                ("changed", 2, "paddr", "APB command changed"),
                                ("repeated", 4, "penable", "access without setup")):
        broken = rows.copy()
        pins, after, before = rows[n]
        broken[n] = (pins | {key: pins[key] ^ 1}, after, before)
        try:
            bridge.check_apb(broken)
        except ValueError as exc:
            require(f"sample {n + 1}" in str(exc) and code in str(exc), exc)
            protocol_errors[label] = str(exc)
        else:
            raise ValueError(f"{label}: undetected APB fault")

    root = work / "fault"
    shutil.copytree(LIB, root)
    path = root / "io/endpoint.xum"
    original = path.read_text()
    cmd = [XUMI, HERE / (top + ".xum"), "--library-root", root]
    first = {}
    for name, old, new in (("setup", "psel & penable & ready_in", "psel & ready_in"),
                           ("waiting", "psel & penable & ready_in", "psel & penable"),
                           ("ignore_error", "complete & fault", "complete & !complete")):
        path.write_text(edit(original, old, new))
        result = subprocess.run([*cmd, "--sim", "vectors.jsonl"], cwd=work, capture_output=True,
                                text=True, timeout=20)
        witness = re.search(r"E_MISMATCH: sample \d+ phase=\w+ signal=\w+ expected=\d+ actual=\d+",
                            result.stderr)
        require(result.returncode == 1 and witness, (top, name, result.stderr))
        first[name] = witness.group()
    path.write_text(original)
    replay(work, cmd, rows)
    return dict(trace=protocol_errors, endpoint=first)


def inline(work, source, inputs, outputs, rows):
    """Hold the input port and wait policy fixed when measuring library overhead."""
    body = edit(source.read_text(), "in rst: bit,", "in rst: bit, in ready_in: bit,")
    body = edit(body, "let access = psel & penable", "let access = psel & penable & ready_in")
    body = edit(body, "drive pready = 1", "drive pready = ready_in")
    (work / source.name).write_text(body)
    cmd = [XUMI, source.name]
    replay(work, cmd, rows)
    return hardware(work, cmd, source.stem, inputs, outputs, rows)


def interop(work, cls, target):
    """Keep both directions of each physical handshake visible."""
    inputs, outputs, rows, counts = bridge_case(cls)
    bus = instance("bus", "apb_bridge", {k: k for k in MASTER} | {p: f"dev.{p}" for p in REPLY})
    links = {p: f"bus.{p}" for p in APB}
    if cls is basic.Gpio:
        links["gpio_in"] = "gpio_in"
    dev = instance("dev", target, dict(links, ready_in="ready_in"))
    header = ports([("", "in", inputs), ("", "out", outputs)])
    drives = [f"        drive {p} = {'dev' if p in cls.OUTPUTS else 'bus'}.{p}" for p in outputs]
    text = ["module paired(", "    in clk: clock,", header, ") {",
            "    sync rising(clk) reset high(rst) {", bus, dev, *drives, "    }", "}"]
    (work / "paired.xum").write_text("\n".join(text) + "\n")
    cmd = [XUMI, "paired.xum", "--lib", AXI / "apb_bridge.xum", "--lib", HERE / (target + ".xum"),
           "--library-root", LIB, "--library-root", AXI / "lib"]
    replay(work, cmd, rows)
    return dict(counts, costs=hardware(work, cmd, "paired", inputs, outputs, rows))


def consumer(work, cls):
    rows, zero = cls.suite()
    old_top, = cls.GRAPH
    original = [XUMI, HERE.parents[3] / "examples/mcu" / (old_top + ".xum")]
    zero["samples"] = replay(work, original, rows)
    zero["original"] = hardware(work, original, old_top, cls.INPUTS, cls.OUTPUTS, rows)
    top = cls.__name__.lower() + "_target"
    cmd = [XUMI, HERE / (top + ".xum"), "--library-root", LIB]
    replay(work, cmd, [(dict(p, ready_in=1), after, before) for p, after, before in rows])

    inputs = dict(cls.INPUTS, ready_in=1)
    rows = list(stalled(cls))
    if cls is basic.Gpio:
        short = vectors_text(SimpleNamespace(vectors=rows[:4]))
        require(short == (HERE / "gpio.jsonl").read_text(), "stale GPIO example")
    counts = bridge.check_apb(rows)
    counts["samples"] = replay(work, cmd, rows)
    errors = mutations(work, top, rows)
    versions(work, top, rows)
    counts["inline"] = inline(work, original[1], inputs, cls.OUTPUTS, rows)
    counts["costs"] = hardware(work, cmd, top, inputs, cls.OUTPUTS, rows)
    return dict(zero_wait=zero, variable_wait=counts, mutations=errors, paired=interop(work, cls, top))


def main():
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for root in LIB, V2:
            results[root.name] = {
                w: replay(work, [XUMI, root / "io/endpoint.xum", "-P", f"W={w}"],
                          list(truth(w, root == V2))) for w in (1, 17, 32, 65)}
        for cls in (basic.Gpio, basic.Timer):
            folder = work / cls.__name__
            folder.mkdir()
            results[cls.__name__] = consumer(folder, cls)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
