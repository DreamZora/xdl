"""Cross-check an isolated native extension with the original independent byte oracle."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.stage132.physical.oracle import OUTPUTS, samples
from experiments.stage133.__main__ import sandbox
from experiments.stage133packages.__main__ import run

HERE = Path(__file__).resolve().parent
ORIGINAL = HERE.parent / "stage132/physical"


def replay(work):
    rows, counts = samples(True, 256)
    result = work / "result"
    events = (result / "events.jsonl").read_text().splitlines()
    observed = (result / "logical.jsonl").read_text().splitlines()
    summary = json.loads(observed.pop())
    if (summary["engine"], summary["status"], summary["events"], summary["checked"]) != (
            "interpreter", "ok", len(events), len(events) - 1):
        raise AssertionError(summary)
    if len(events) != 2 * len(rows) or len(observed) != len(events):
        raise AssertionError("incomplete trace")
    for i, row in enumerate(rows):
        for clk, phase in enumerate(("before", "after")):
            n = 2 * i + clk
            item = json.loads(events[n])
            pins = {**row["inputs"], "clk": clk}
            if item["inputs"] != pins:
                raise AssertionError((n + 1, pins, item))
            actual = json.loads(observed[n])
            if row[phase] is None:
                if "expect" in item or actual["after"]["q"] is not None:
                    raise AssertionError(("X before first reset", actual))
                continue
            expected = {}
            for name, word in row[phase].items():
                if word["known"] != (1 << OUTPUTS[name]) - 1:
                    raise AssertionError((n + 1, name, word))
                expected[name] = word["value"]
            if item.get("expect") != expected or actual != {"event": n + 1, "after": expected}:
                raise AssertionError((n + 1, expected, item, actual))
    cells = json.loads((result / "mapped.json").read_text())["modules"]["mapped_pair"]["cells"]
    print(dict(Counter(cell["type"] for cell in cells.values())))
    print(counts)
    print((result / "physical.txt").read_text(), end="")


def check(xumi, work):
    package = shutil.copytree(HERE / "quicklogic", work / "package")
    shutil.copy(ORIGINAL / "dual_port.xum", work)
    rtl = Path(shutil.copy(ORIGINAL / "macro/xc7_pair.v", work))

    # Debian-layout Yosys and matching runtime models; no development tree.
    share = Path(shutil.which("yosys")).resolve().parents[1] / "share/yosys"
    cmd = sandbox(xumi, work)
    for name in ("quicklogic", "abc9_map.v", "abc9_model.v", "abc9_unmap.v",
                 "simlib.v", "cmp2lut.v", "mul2dsp.v"):
        cmd.extend(["--ro-bind", share / name, f"/usr/share/yosys/{name}"])
    q = "/usr/share/yosys/quicklogic/qlf_k6n10f"
    package_args = ["extensions", "--extension", "package"]
    run(cmd, *package_args, "--write-lock", "model.lock")
    task = [*package_args, "--run", "quicklogic.dual_port:replay", "--trust",
            "--input", "source=dual_port.xum", "--input", "rtl=xc7_pair.v",
            "--tool", "yosys=/usr/bin/yosys", "--tool", "iverilog=/usr/bin/iverilog",
            "--tool", "vvp=/usr/bin/vvp", "--input", f"cells={q}/cells_sim.v",
            "--input", f"brams={q}/brams_sim.v", "--input", f"fifo={q}/TDP18K_FIFO.v",
            "--input", f"sram={q}/sram1024x18_mem.v", "--input", f"ctl={q}/ufifo_ctl.v",
            "--input", "simlib=/usr/share/yosys/simlib.v", "--out", "result"]

    # All source and device models stay unchanged for the export experiment.
    script = package / "map.ys"
    mapped = script.read_text()
    script.write_text(mapped.replace(" -noexpr", ""))
    run(cmd, *task, error="cycle 1 clk=1")
    script.write_text(mapped)
    task.extend(["--locked", "model.lock"])
    source = rtl.read_text()
    rtl.write_text(source.replace("data[31:24] : data[15:8]", "data[23:16] : data[15:8]"))
    run(cmd, *task, error="cycle 133 macro data byte 1")
    if (work / "result").exists():
        raise AssertionError("failed task leaked a delivery")
    rtl.write_text(source)
    task_report = run(cmd, *task)
    replay(work)
    if task_report != json.loads((work / "result/task.json").read_bytes()):
        raise AssertionError("inconsistent task record")
    if not run(cmd, *task, "--check")["verified"]:
        raise AssertionError("rebuild failed")
    print("Wrong LUT export and byte rejected; locked recovery and rebuild passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as root:
        check(args.xumi, Path(root))
