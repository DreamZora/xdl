"""Reconstruct complete test expectations with the stage 26 driver and independent audits."""
import json

from xumi_tools.project.manifest import digest
from ..r8 import system
from ..stage26cpu import audit, workspace
from ..stage26cpu.project import Build, EVENT, HERE, IMAGE, PINS
from ..stage26cpu.stimulus import CASES, Stimulus, pack, trace_digest

ARCHIVE = json.loads((HERE / "results.json").read_bytes())
LAYOUTS = json.loads((HERE / "workspace.json").read_bytes())["layouts"]
IMAGES = {"CODE": "code.hex", "DATA": "data.hex"}
TABLE = '\n[images]\nCODE = "code.hex"\nDATA = "data.hex"\n'


def require(ok, details):
    if not ok:
        raise ValueError(details)


def write_rows(path, inputs, outputs):
    with path.open("x") as stream:
        for pins, expected in zip(inputs, outputs, strict=True):
            stream.write(json.dumps(dict(inputs=pins, expect=expected), separators=(",", ":")) + "\n")


def original(design, compiler, mode):
    path = design.work / f"{mode}-boot.jsonl"
    with path.open("x") as log:
        trace = system.capture(compiler, design.work, design.args, record=log)
    summary = system.inspect(trace, mode)
    record = {key: summary[key] for key in ("firmware", "memory", "uart")}
    record.update(sha256=digest(path), events=len(trace.external) + len(trace.rom))
    require(json.loads(json.dumps(record)) == ARCHIVE["original"][mode], mode)
    return {"boot": path}


def dirty_cases(design, compiler, mode):
    tests = {}
    for case in CASES:
        if case.mode != mode:
            continue
        s = Stimulus(case)
        rows = s.capture(design, compiler)
        outcome = audit.inspect(s, rows)
        outcome.update(events=len(rows), inputs_sha256=trace_digest(pack(EVENT, s.events)),
                       outputs_sha256=trace_digest(pack(PINS, rows)))
        require(json.loads(json.dumps(outcome)) == ARCHIVE["cases"][case.name], case.name)
        path = design.work / f"{case.name}.jsonl"
        write_rows(path, s.events, rows)
        tests[case.name] = path
    (design.work / "trace.jsonl").unlink()
    return tests


def scan(design, compiler):
    """No rising edges or live I/O. Inspect both pages while both resets are asserted."""
    pins = [dict(sys_clk=0, io_clk=0, rst_n=0, gpio_i=0, scan=1, scan_addr=i) for i in range(256)]
    work = design.work
    stimulus = work / "scan-input.jsonl"
    stimulus.write_text("".join(json.dumps(dict(inputs=i)) + "\n" for i in pins))
    lines = design.xumi(compiler, "--events", stimulus.name).splitlines()
    stimulus.unlink()
    require(json.loads(lines.pop()) == dict(status="ok", engine="interpreter", checked=0,
                                             events=256), "incomplete scan")
    rows = []
    for index, line in enumerate(lines, 1):
        reply = json.loads(line)
        require(reply["event"] == index, reply)
        rows.append(reply["after"])

    def words(path):
        return [int(word, 16) for word in path.read_text().splitlines()]

    before, after = words(work / "code.hex"), words(IMAGE)
    require([r["probe_rom"] for r in rows] == before, "ROM scan")
    require([r["probe_ram"] for r in rows] == words(work / "data.hex"), "RAM scan")
    first = next(i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b)
    require(first == 1, "changed firmware prefix")
    write_rows(work / "scan-original.jsonl", pins, rows)
    write_rows(work / "scan-dirty.jsonl", pins,
               [r | dict(probe_rom=w) for r, w in zip(rows, after, strict=True)])
    return dict(event=first + 1, expected=before[first], actual=after[first])


def materialize(base, compiler):
    cases, switch = {}, None
    for program in ("original", "dirty"):
        work = base / program
        for mode in ("off", "handoff"):
            key = f"{program}/{mode}"
            path = workspace.materialize(work, mode, program == "dirty")
            machine = work / f"machine-{mode}.toml"
            machine.write_text(machine.read_text() + TABLE)
            images = {k: digest(work / v) for k, v in IMAGES.items()}
            require(images == ARCHIVE["projects"][key]["images"], key)
            # Only the historical oracle receives explicit image arguments.
            design = Build(work, LAYOUTS[key]["args"])
            if key == "original/off":
                switch = scan(design, compiler)
                (work / "switch.toml").write_text(
                    path.read_text() + '\n[tests]\nscan = "scan.jsonl"\n')
            capture = original if program == "original" else dirty_cases
            tests = capture(design, compiler, mode)
            path.write_text(path.read_text() + "\n[tests]\n" +
                            "".join(f'{k} = "{p.name}"\n' for k, p in tests.items()))
            cases[key] = path
            print(key, LAYOUTS[key]["events"], flush=True)
    return cases, switch
