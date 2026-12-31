"""Replay the calibration lookup and independent palette edits against a single table."""

from experiments.holdout import submitted
import argparse
from dataclasses import replace as changed
from difflib import SequenceMatcher
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case, replace
from experiments.stage92.delay.__main__ import hardware, interpreted
from experiments.stage108hold.device import mapped
from .oracle import FAULTS, SHAPES, ports, trace


HERE = Path(__file__).resolve().parent
LIBRARY = HERE.parent / "stage119/lib"
MUTATIONS = {
    "wrong_reference": ("loopback ? probe : ref_id", "probe"),
    "lost_hold": ("re = requests", "re = cat(sample | inspect, sample)"),
    "full_write": ("mask = lanes", "mask = 511"),  # W = 9 only
    "early_forward": ("POLICY = 1", "POLICY = 2"),
}


def state(ir, job):
    definitions = ir.get("definitions", {job.top: ir})
    arrays = []
    registers = 0

    def visit(key):
        nonlocal registers
        unit = definitions[key]
        arrays.extend(unit.get("memories", {}).values())
        registers += sum(s["width"] for s in unit["signals"].values() if s["role"] == "register")
        for instance in unit.get("instances", {}).values():
            visit(instance["definition"])

    visit(job.top)
    w, d = job.params["W"], job.params["D"]
    require(len(arrays) == 2 and registers == (2 if job.top == "calibrate" else 0), job.name)
    for ram in arrays:
        require((ram["width"], ram["depth"]) == (w, d) and ram["read"]["mode"] == "read_old"
                and ram["read"]["latency"] == 1 and ram["write"]["mask"] is not None, ram)
    return dict(definitions=len(definitions), arrays=len(arrays), array_bits=2*w*d,
                read_bits=2*w, register_bits=registers)


def run(exe, source, top, arm, w, d, fault=None):
    text = source.read_text()
    rows, counts = trace(top, w, d)
    if fault:
        text = replace(text, *MUTATIONS[fault])
    name = f"{top}-{arm}-{w}-{d}"
    job = Case(name, top, text, *ports(top, w, d), dict(W=w, D=d), rows, counts, arm == "library")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / f"{top}.xum"
        path.write_text(text)
        cmd = [exe, path.name, "-P", f"W={w}", "-P", f"D={d}"]
        if arm == "library":
            cmd.extend(["--library-root", LIBRARY])
        actual = interpreted(work, cmd, job)
        differences = compare(rows, actual)
        if arm == "original" or fault:
            require(differences, (name, fault))
            first = min(v["first"] for v in differences.values())
            result = dict(cycle=(first + 1)//2, phase="before" if first % 2 else "after",
                          differences=differences)
            if not fault:
                return result
            bad, _ = trace(top, w, d, fault)
            require(not compare(bad, actual), (name, fault, "unexpected faulty trajectory"))
            job = changed(job, rows=bad)
        else:
            require(not differences, (name, differences))
            ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=job.notice))
            result = dict(w=w, d=d, counts=counts, notice=job.notice, state=state(ir, job))
        for fmt, lang in (("sv", "-g2012"), ("v", "-g2005")):
            rtl = run_xumi(work, *cmd, "--emit", fmt, notice=job.notice)
            (work / f"design.{fmt}").write_text(rtl)
            call(work, "iverilog", lang, "-tnull", "-s", top, f"design.{fmt}")
        result["costs"] = hardware(work, cmd, job)
        if not fault and (w, d) == SHAPES[top][1]:
            # Unlike uninitialized Xumi state, cells_sim.v sets SB_DFF* Q to zero.
            cold = {p: "0" * n for p, n in job.outputs.items()}
            pins = [(rows[0][0], cold), *rows[1:]]
            result["hx8k"] = mapped(work, changed(job, rows=pins))
        return result


def score(exe, arm):
    path = submitted(HERE / "answers") / arm / "palette.xum"
    starter = (HERE / "edit/palette.xum").read_text()
    final = path.read_text()
    require(starter.split("    sync")[0] in final and final.count("module ") == 1, arm)
    require(("memory.multi_read" in final) == (arm == "library"), arm)
    edits = SequenceMatcher(None, starter.splitlines(), final.splitlines()).get_opcodes()
    added = sum(b - a for kind, _, _, a, b in edits if kind != "equal")
    removed = sum(b - a for kind, a, b, _, _ in edits if kind != "equal")
    return dict(added=added, removed=removed,
                cases=[run(exe, path, "palette", arm, *shape) for shape in SHAPES["palette"]])


def check(exe):
    arms = ("library", "direct")
    original = run(exe, HERE / "edit/palette.xum", "palette", "original", 6, 4)
    sources = {arm: HERE / "calibration" / f"{arm}.xum" for arm in arms}
    calibration = {arm: [run(exe, source, "calibrate", arm, *shape) for shape in SHAPES["calibrate"]]
                   for arm, source in sources.items()}
    faults = {f: run(exe, sources["library"], "calibrate", "library", 9, 8, f) for f in FAULTS}
    return dict(calibration=calibration, faults=faults, before_edit=original,
                palette={arm: score(exe, arm) for arm in arms})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    print(json.dumps(check(compiler), indent=2, sort_keys=True))
