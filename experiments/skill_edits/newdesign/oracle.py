"""Rank complete frames independently of how the circuit stores its running peak."""
from collections import Counter
import json
from random import Random
import subprocess

TOP = "burst_peak"
SHAPES = ((12, 5), (1, 1), (5, 13), (65, 7))


def stimuli(w, t):
    top = (1 << w) - 1
    mark = (1 << t) - 1
    high = 1 << (w - 1)
    # Zero tie, blocked final sample, simultaneous replacement, cancellation
    # with and without consumption, and reset with both storage slots occupied.
    # rst cancel valid data tag last take
    yield 1, 0, 1, top, mark, 1, 0
    yield 0, 0, 1, 0, mark, 0, 0
    yield 0, 0, 0, top, 0, 1, 1
    yield 0, 0, 1, 0, 0, 1, 0
    yield 0, 0, 1, high - 1, 0, 0, 0
    yield 0, 0, 1, top, mark, 1, 0
    yield 0, 0, 1, high, 1, 1, 1
    yield 0, 0, 1, top, 0, 0, 0
    yield 0, 1, 1, top, mark, 1, 0
    yield 0, 0, 1, 0, mark, 1, 1
    yield 0, 1, 1, top, mark, 1, 1
    yield 0, 0, 1, top, mark, 1, 1
    yield 0, 0, 1, high, 0, 0, 0
    yield 1, 0, 1, top, mark, 1, 1
    yield 0, 0, 1, 0, 0, 1, 0

    rng = Random(3700 + w)
    for i in range(384):
        data = rng.choice((0, high, top, rng.getrandbits(w)))
        tag = rng.getrandbits(t)
        yield (int(i % 97 == 65), int(rng.randrange(13) == 0), int(rng.randrange(4) > 0),
               data, tag, int(rng.randrange(3) == 0), int(rng.randrange(3) == 0))
    yield 0, 0, 1, 0, 0, 1, 1
    yield 0, 0, 0, 0, 0, 0, 1


def model(samples):
    frame = []
    report = None
    rows = []
    counts = Counter()
    for rst, cancel, valid, data, tag, last, take in samples:
        pins = dict(rst=rst, cancel=cancel, valid=valid, data=data, tag=tag, last=last, take=take)

        def observe():
            room = report is None or take or not last
            value, label = report or (0, 0)
            return dict(ready=int(not cancel and room), pending=int(report is not None),
                        peak=value, peak_tag=label)

        row = dict(inputs=pins)
        if rows:
            row["before"] = observe()
        if rst:
            counts["flushed"] += report is not None
            report = None
            frame.clear()
        else:
            if report is not None and take:
                counts["delivered"] += 1
                report = None
            if cancel:
                counts["aborted"] += bool(frame)
                frame.clear()
            elif valid:
                if last and report is not None:
                    counts["blocked"] += 1
                else:
                    counts["accepted"] += 1
                    counts["behind_report"] += report is not None
                    frame.append((data, tag))
                    if last:
                        # Python's max keeps the first occurrence among equal keys.
                        report = max(frame, key=lambda sample: sample[0])
                        counts["completed"] += 1
                        frame.clear()
        row["expect"] = observe()
        rows.append(row)
    assert not frame and report is None
    assert counts["completed"] == counts["delivered"] + counts["flushed"]
    return rows, dict(counts)


def default_rows():
    return model(stimuli(*SHAPES[0]))[0]


def invoke(work, cmd, data=None):
    run = subprocess.run(cmd, cwd=work, input=data, capture_output=True, text=True, timeout=60)
    if run.returncode:
        raise AssertionError(run.stderr[:600] or run.stdout[:600])
    return run.stdout


def inventory(work, cmd, w, t):
    ir = json.loads(invoke(work, [*cmd, "--emit", "ir"]))
    assert ir.get("module") == TOP and not ir.get("definitions"), "expected one module"
    assert ir["parameters"] == dict(W=w, T=t), ir["parameters"]
    signals = ir["signals"]
    ports = {
        "input": dict(clk="clock", rst="bit", cancel="bit", valid="bit",
                      data=f"uint[{w}]", tag=f"uint[{t}]", last="bit", take="bit"),
        "output": dict(ready="bit", pending="bit", peak=f"uint[{w}]", peak_tag=f"uint[{t}]"),
    }
    for direction, expected in ports.items():
        actual = {name: p["type"] for name, p in signals.items() if p["direction"] == direction}
        assert actual == expected, (direction, actual, expected)
    domain, = ir["domains"].values()
    assert (domain["clock"], domain["edge"]) == ("clk", "rising"), domain
    assert domain["reset"] == dict(signal="rst", mode="sync", active_high=True,
                                   release_stages=0, priority="before_update"), domain
    assert not ir.get("memories") and not ir.get("latch"), "only register state permitted"
    bits = sum(s["width"] for s in signals.values() if s["role"] == "register")
    assert bits <= 2 * (w + t + 1), ("register_bits", bits, w, t)
    return bits


def replay(work, cmd, rows, w, t):
    from experiments.stage78lang import word
    from experiments.stage92.delay import Case
    from experiments.stage143memory.hardware import hardware

    inputs = dict(clk=1, rst=1, cancel=1, valid=1, data=w, tag=t, last=1, take=1)
    outputs = dict(ready=1, pending=1, peak=w, peak_tag=t)
    levels = []
    for row in rows:
        for clk, key in enumerate(("before", "expect")):
            values = {pin: word(row[key][pin], width) if key in row else "x" * width
                      for pin, width in outputs.items()}
            levels.append((dict(clk=clk, **row["inputs"]), values))
    case = Case(f"{TOP}-{w}-{t}", TOP, (work / cmd[1]).read_text(),
                inputs, outputs, dict(W=w, T=t), levels, {})
    return hardware(work, cmd, case)


def score(exe, task, work, *, orc=False, hardware=False):
    assert task == "create", task
    checks = {}
    for w, t in SHAPES:
        cmd = [exe, TOP + ".xdl"]
        if (w, t) != SHAPES[0]:
            cmd.extend(["-P", f"W={w}", "-P", f"T={t}"])
        rows, report = model(stimuli(w, t))
        data = "".join(json.dumps(row) + "\n" for row in rows)
        for engine in (("interpreter", "orc") if orc else ("interpreter",)):
            output = invoke(work, [*cmd, "--engine", engine, "--sim", "-"], data)
            trace = [json.loads(line) for line in output.splitlines()]
            assert trace and trace.pop() == dict(engine=engine, samples=len(rows),
                                                 status="ok", checked=len(rows)), engine
            for i, (got, want) in enumerate(zip(trace, rows, strict=True), 1):
                assert got == dict(sample=i, before=want.get("before"),
                                   after=want["expect"]), (engine, i, got, want)
            report[engine] = len(rows)
        report["register_bits"] = inventory(work, cmd, w, t)
        if hardware:
            report["generic"] = replay(work, cmd, rows, w, t)
        checks[f"W{w}_T{t}"] = report
    return checks
