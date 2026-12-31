"""Check the byte recorder against one byte tape, then audit physical replication."""

import argparse
from dataclasses import replace as changed
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case, replace
from experiments.stage92.delay.__main__ import hardware, interpreted
from . import edit
from .oracle import FAULTS, OUTPUTS, inputs, trace
from .physical import physical


HERE = Path(__file__).resolve().parent


def mutate(text, fault):
    if fault in ("priority", "patch_lane", "mask"):
        return replace(text, *{
            "priority": ("let take = sample", "let take = sample & !patch"),
            "patch_lane": ("let odd = bit_at", "let odd = !bit_at"),
            "mask": ("take ? lanes", "take ? 65535"),
        }[fault])
    if "import trial.ports" in text:
        if fault == "lost_hold":
            return replace(text, "re = inspect", "re = (play | inspect)")
        if fault == "cursor":
            return text.replace("slice(probe,", "slice(offset,")
        if fault == "read_new":
            return text.replace("POLICY = 1", "POLICY = 2")
    if fault == "lost_hold":
        text = replace(text, "1), inspect)", "1), (play | inspect))")
        return replace(text, "next second = inspect ?", "next second = (play | inspect) ?")
    if fault == "cursor":
        return text.replace("slice(probe,", "slice(offset,").replace("bit_at(probe,", "bit_at(offset,")
    if fault == "read_new":
        return text.replace("read_old(", "read_new(")
    raise ValueError(fault)


def inventory(ir, depth):
    definitions = ir.get("definitions", {"recorder": ir})
    memories = []
    regs = 0

    def walk(name):
        nonlocal regs
        unit = definitions[name]
        memories.extend(unit.get("memories", {}).values())
        regs += sum(s["width"] for s in unit["signals"].values() if s["role"] == "register")
        for child in unit.get("instances", {}).values():
            walk(child["definition"])

    walk("recorder")
    total = sum(m["width"] * m["depth"] for m in memories)
    require(total == depth * 16 * 2, memories)
    for ram in memories:
        require(ram["read"]["mode"] == "read_old" and ram["read"]["latency"] == 1
                and ram["write"]["mask"] is not None, ram)
    return dict(definitions=len(definitions), arrays=len(memories), array_bits=total,
                read_bits=sum(m["width"] for m in memories), registers=regs)


def run(compiler, source, depth, fault=None, disabled=False):
    text = (HERE / f"{source}.xum").read_text()
    if fault:
        text = mutate(text, fault)
    rows, counts = trace(depth)
    if disabled:
        target, = [line for line in text.splitlines() if "drive view =" in line]
        text = replace(text, target, "        drive view = 0")
        rows = [(pins, dict(state, view="0"*8)) for pins, state in rows]
    label = f"{source}/{depth}/{fault or ('no-audit' if disabled else 'both')}"
    job = Case(label, "recorder", text, inputs(depth), OUTPUTS, dict(D=depth), rows, counts,
               notice=(source == "library" and depth == 8))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/"recorder.xum").write_text(text)
        cmd = [compiler, "recorder.xum", "-P", f"D={depth}"]
        if source == "library":
            cmd.extend(["--library-root", HERE.parent/"lib", "--library-root", HERE.parents[2]/"stdlib"])
        actual = interpreted(work, cmd, job)
        diff = compare(rows, actual)
        if fault:
            require(diff, ("missed", label))
            bad, _ = trace(depth, fault)
            require(not compare(bad, actual), (label, "unintended fault"))
            first = min(d["first"] for d in diff.values())
            require(first % 2 == 0, diff)
            result = dict(cycle=first//2, phase="after", pins=diff)
            job = changed(job, rows=bad)
        else:
            require(not diff, (label, diff))
            ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=job.notice))
            result = dict(counts=counts, state=inventory(ir, depth))
        for fmt, lang in (("sv", "-g2012"), ("v", "-g2005")):
            rtl = run_xumi(work, *cmd, "--emit", fmt, notice=job.notice)
            (work / f"dut.{fmt}").write_text(rtl)
            call(work, "iverilog", lang, "-tnull", "-s", job.top, f"dut.{fmt}")
        if depth == 8:
            result["generic"] = hardware(work, cmd, job)
        else:
            result["hx8k"] = physical(work, job)
            require(len(result["hx8k"]["readers"]) == (1 if disabled else 2), label)
        return result


def suite(compiler):
    recorder = {}
    for name in ("direct", "library"):
        recorder[name] = dict(small=run(compiler, name, 8), large=run(compiler, name, 256),
                              disabled=run(compiler, name, 256, disabled=True),
                              mutations={fault: run(compiler, name, 8, fault) for fault in FAULTS})
    answers = {arm: edit.score(compiler, arm) for arm in ("typed", "packed")}
    old = edit.run(compiler, edit.START, *edit.SHAPES[1], arm="original")
    return dict(recorder=recorder, original=old, answers=answers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    print(json.dumps(suite(parser.parse_args().compiler.resolve(strict=True)), sort_keys=True, indent=2))
