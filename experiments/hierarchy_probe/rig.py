"""Probe a forward-only event path. Pulses are 96 cycles apart to avoid backpressure."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7a.session import request
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run, write_dut, yosys_read

FIXTURE = Path(__file__).with_name("rig")
LIBS = {"Counter.xdl": "counter/next.xdl", "lanes/EdgeDetect.xdl": "edge_detect/next.xdl",
        "lanes/Fifo2.xdl": "fifo2/next.xdl", "lanes/UartTx.xdl": "uart/UartTx.xdl"}
GRAPH = {
    "Rig": {"p": "Dual", "q": "Dual", "stats": "Monitor"},
    "Dual": {"fast": "Sender$DIV$3", "slow": "Sender$DIV$8"},
    "Monitor": {"count": "Counter$W$16"},
    "Counter$W$8": {}, "Counter$W$16": {}, "Fifo2$W$8": {}, "EdgeDetect": {},
}
for div in (3, 8):
    GRAPH[f"Sender$DIV${div}"] = dict(count="Counter$W$8", edge_in="EdgeDetect",
                                     transmitter=f"UartTx$DIV${div}")
    GRAPH[f"UartTx$DIV${div}"] = {"queue": "Fifo2$W$8"}


def serial(t, lane):
    # First pulse at 2+3 * lane, then edge detection and FIFO cost two cycles.
    byte, elapsed = divmod(t - 4 - 3 * lane, 96)
    bit = elapsed // (3 if lane % 2 == 0 else 8)
    if byte < 0 or bit > 8:
        return 1
    return (byte >> (bit - 1)) & 1 if bit else 0


def stimulus():
    rows, low = [], 0
    for t in range(1, 770):
        pins = {k: int(t >= 2 + 3 * i and (t - 2 - 3 * i) % 96 == 0) for i, k in enumerate("abcd")}
        pins["rst"] = int(t == 1)
        low += 1 - serial(t - 1, 0)
        outputs = {"t" + k: serial(t, i) for i, k in enumerate("abcd")}
        rows.append((pins, dict(outputs, n=low)))
    return SimpleNamespace(vectors=rows)


def edits(work, command):
    shared = {"Rig", "Dual", "Sender$DIV$3", "Sender$DIV$8"}
    with subprocess.Popen([*command, "--session"], cwd=work, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        def step(label, rebuilt):
            reply = request(process, {}, "timing")
            if reply.get("ok") is not True:
                raise ValueError(reply)
            cold = json.loads(success(invoke(work, command, "--emit", "timing")))
            expect_rebind = label != "unchanged"
            if reply["timing"] != cold or reply["timing_rebound"] is not expect_rebind:
                raise ValueError(f"{label}: stale timing report or incorrect cache decision")
            if (sorted(reply["rebuilt"]) != sorted(rebuilt)
                    or sorted(reply["reused"]) != sorted(GRAPH.keys() - rebuilt)):
                raise ValueError(f"{label}: unexpected rebuild {reply['rebuilt']}")
            print(label, len(rebuilt), reply["timing_rebound"])

        step("initial", set(GRAPH))
        step("unchanged", set())
        for path, rebuilt in [("one.xdlt", set()), ("monitor/Monitor.xdl", {"Rig", "Monitor"}),
                              ("lanes/EdgeDetect.xdl", shared | {"EdgeDetect"}),
                              ("Counter.xdl", shared | {"Monitor", "Counter$W$8", "Counter$W$16"})]:
            file = work / path
            original = file.read_text()
            file.write_text("// move\n" + original)
            step(path, rebuilt)
            file.write_text(original)
            step("restore", rebuilt)
        out, err = process.communicate(timeout=15)
        if process.returncode or out or err:
            raise ValueError(f"unexpected session exit {process.returncode}: {out!r} {err!r}")


def probe(work, compiler):
    for name in ("Rig.xdl", "lanes/Dual.xdl", "lanes/Sender.xdl", "monitor/Monitor.xdl",
                 "board.xdlt", "one.xdlt"):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(FIXTURE / name, work / name)
    for name, source in LIBS.items():
        copyfile(ROOT / "examples" / source, work / name)
    command = [compiler, "Rig.xdl", "--timing", "board.xdlt", "--timing", "one.xdlt"]
    sources = sorted(work.rglob("*.xdl"))
    for file in sources:
        if file.name != "Rig.xdl":
            command.extend(["--lib", str(file.relative_to(work))])

    def execute(*args):
        return success(invoke(work, command, *args))

    check_hierarchy(json.loads(execute("--emit", "ir"))["definitions"], GRAPH)
    report = json.loads(execute("--emit", "timing"))
    clock, = report["clocks"]
    bindings = report["clock_bindings"]
    paths = {b["instance"] for b in bindings if b["root_port"] == "clk"}
    actual = (len(sources), len(GRAPH), max(len(p.split(".")) for p in paths), len(paths))
    if actual != (8, 11, 5, 24) or len(bindings) != 24 or clock["period_ns"] != "10":
        raise ValueError(f"unexpected structure {actual} or clock {clock}")
    leaf, = (b for b in bindings if b["sources"])
    requirement, = leaf["sources"]
    if leaf["instance"] != "Rig.q.slow.transmitter.queue" or requirement["file"] != "one.xdlt":
        raise ValueError(f"incorrect leaf constraint {leaf}")
    print("files, definitions, levels, child paths:", actual, "one 10ns clock")

    case = stimulus()
    (work / "trace.jsonl").write_text(vectors_text(case))
    verify_trace(case, execute("--sim", "trace.jsonl"))
    print("interpreter:", len(case.vectors), "samples")
    domain = SimpleNamespace(reset="rst", clock="clk", edge="rising", active_high=True, async_sync=False)
    design = SimpleNamespace(name="Rig", inputs=dict(clk=1, rst=1, a=1, b=1, c=1, d=1),
                             outputs=dict(ta=1, tb=1, tc=1, td=1, n=16),
                             latch=None, domains={"default": domain})
    for mode in ("sv", "v"):
        write_dut(work, execute("--emit", mode), mode)
        simulate(work, design, case.vectors, mode)
        run(work, "yosys", "-q", "-p", f"{yosys_read(mode)}; hierarchy -check -top Rig; "
            "proc; flatten; check -assert; scc -expect 0; synth -top Rig -noabc; check -assert")
        print(mode, "parse +", len(case.vectors), "samples + synthesis ok")
    edits(work, command)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    with TemporaryDirectory() as directory:
        probe(Path(directory), parser.parse_args().compiler.resolve())
