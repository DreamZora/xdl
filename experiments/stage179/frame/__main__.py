"""Exercise the typed capture path and its handwritten control in a standalone Xumi."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage141events.__main__ import sandbox
from experiments.through172.physical.fixture import Design
from .oracle import interface, suite


HERE = Path(__file__).resolve().parent
LIBS = ["--library-root", "stdlib"]


def change(source, old, new):
    require(source.count(old) == 1, old)
    return source.replace(old, new)


def prepare(work, exe, mark):
    app = work.resolve() / "app"
    app.mkdir()
    copytree(HERE.parents[2]/"stdlib/std", app/"stdlib/std")
    for name in ("capture.xum", "side.json", "spec.json"):
        copyfile(HERE/name, app/name)
    for name in ("producer.xum", "frame_path.xum"):
        source = (HERE/name).read_text()
        (app/name).write_text(change(source, "mark: uint[2]", f"mark: uint[{mark}]"))
    return app, sandbox(exe.resolve(strict=True), app)


def design_args(mark):
    return ["capture.xum", "--lib", "producer.xum", "--lib", "frame_path.xum",
            *LIBS, "-P", f"M={mark}"]


def generate(app, box, mark):
    cmd = [*box, "wiring"]
    spec = "spec.json"
    (app/"frame_path.xum").unlink()  # No handwritten module in the generation sandbox.
    plan, = json.loads(call(app, *cmd, "plan", spec, *LIBS))["candidates"]
    require(plan["choice"] == "chain", plan)
    source = call(app, *cmd, "emit", spec, "chain", *LIBS)
    (app/"frame_path.xum").write_text(source)
    audited = json.loads(call(app, *cmd, "check", spec, "frame_path.xum", *LIBS))
    pins = set(plan["contract"]["checks"])
    require(pins and set(audited["checked"]) == pins, audited)
    for name in ("steps", "estimate"):
        require(audited["chain"][name] == plan[name], name)
    stages = {s["name"]: s["state_bits"] for s in plan["steps"]}
    expected = {2: dict(spill=32, pick=3, store=66), 4: dict(spill=36, pick=3, store=74)}
    require(stages == expected[mark] and sum(stages.values()) == plan["estimate"]["state_bits"],
            (mark, stages))
    return dict(stages=stages, pins=len(pins))


def hardware_case(work: Path, exe: Path, extended: bool, generated: bool):
    """Use the same input calendar and checked source for RTL and device replay."""
    mark = 4 if extended else 2
    app, box = prepare(work, exe, mark)
    if generated:
        generate(app, box, mark)
    rows, _ = suite(mark)
    pins = [(r["inputs"], {k: v for k, v in r["expect"].items() if v is not None} or None, None)
            for r in rows]
    return [*box, *design_args(mark)], Design("capture", ("clk",), *interface(mark), pins)


def capacity(app, cmd, engine, width):
    # Keep both producers asserted with stable, repeatable one-item frames.
    # Stop the probe before releasing backpressure; suite() checks the drain.
    cycles = [dict(inputs=dict(clk=level, rst=int(t == 0), samples=1 | (2 << width),
                               valid=3 if t else 0, last=3, take=0, side=0))
              for t in range(21) for level in (0, 1)]
    (app/"blocked.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cycles))
    text = call(app, *cmd, "--events", "blocked.jsonl", "--engine", engine)
    trace = list(map(json.loads, text.splitlines()))
    require(trace.pop() == dict(status="ok", engine=engine, checked=0, events=len(cycles))
            and len(trace) == len(cycles), "incomplete capacity probe")
    return sum(row["after"]["ready"].bit_count() for row in trace[2::2])


def reject_stale(app, box):
    # First only the producers are edited. Then the outer interface follows,
    # leaving the manually copied local payload stale in frame_path alone.
    path = app/"frame_path.xum"
    fresh = path.read_text()
    path.write_text((HERE/"frame_path.xum").read_text())
    for mark in (2, 4):
        error = call(app, *box, "resources", *design_args(mark), fails=True)
        require("E_TYPE" in error, error)
    path.write_text(fresh)


def reject_wrong_output(app, box, args, engine, expected):
    path = app/"capture.xum"
    original = path.read_text()
    failures = {}
    for old, new, pin, want in (("pixels[1][0]", "pixels[0][1]", "corner", 3),
                                ("next held = side", "next held = slice(raw, 7, 0)", "echo", 29)):
        path.write_text(change(original, old, new))
        if pin == "echo":
            err = call(app, *box, "wiring", "check", "side.json", *args, fails=True)
            require("capture.held" in err and '"side"' in err, err)
        run = subprocess.run([*box, *args, "--events", "frames.jsonl", "--engine", engine],
                             cwd=app, capture_output=True, text=True, timeout=75)
        first = f"E_MISMATCH: event 4 signal={pin} expected={want} actual=0 "
        require(run.returncode == 1 and first in run.stderr, (first, run.stderr))
        require(list(map(json.loads, run.stdout.splitlines())) == expected[:3], run.stdout)
        failures[pin] = dict(event=4, expected=want, actual=0)
        path.write_text(original)
    return failures


def run(work, exe, engine, mark):
    app, box = prepare(work, exe, mark)
    rows, history = suite(mark)
    (app/"frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    expected = [dict(event=i, after=r["expect"]) for i, r in enumerate(rows, 1)]
    expected.append(dict(status="ok", engine=engine, events=len(rows), checked=len(rows)))
    args = design_args(mark)
    cmd = [*box, *args]
    if mark == 4:
        reject_stale(app, box)
    hand = app/"frame_path.xum"
    original = hand.read_text()
    hand.write_text(change(original, "MODE = 2", "MODE = 2 + 2 * i"))
    missing = capacity(app, cmd, engine, mark + 12)
    require(missing == 4, missing)
    hand.write_text(change(original, "MODE = 2", "MODE = 4"))
    bypass = capacity(app, cmd, engine, mark + 12)
    require(bypass == 3, bypass)
    hand.write_text(original)
    result = dict(events=len(rows), history=history, one_slot=missing, bypass=bypass)
    for name in ("hand", "generated"):
        if name == "generated":
            result["plan"] = generate(app, box, mark)
            result["faults"] = reject_wrong_output(app, box, args, engine, expected)
        call(app, *box, "wiring", "check", "side.json", *args)
        bits = json.loads(call(app, *box, "resources", *args))["estimate"]["state_bits"]
        require(bits == {2: 117, 4: 129}[mark], (name, mark, bits))
        buffered = capacity(app, cmd, engine, mark + 12)
        require(buffered == 5, (name, mark, buffered))
        trace = call(app, *cmd, "--events", "frames.jsonl", "--engine", engine)
        for got, want in zip(map(json.loads, trace.splitlines()), expected, strict=True):
            require(got == want, (name, got, want))
        result[name] = dict(state_bits=bits, capacity=buffered)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    args = parser.parse_args()
    report = dict(engines=[], samples={})
    for engine, exe in (("interpreter", args.compiler), ("orc", args.jit)):
        if exe:
            report["engines"].append(engine)
            for mark in (2, 4):
                with TemporaryDirectory() as work:
                    result = run(Path(work), exe, engine, mark)
                require(report["samples"].setdefault(mark, result) == result, (engine, mark))
    require(report["samples"][2]["history"] == report["samples"][4]["history"],
            "width edit changed the delivery calendar or frame sums")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
