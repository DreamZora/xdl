"""Run the five paired projects and two memory policies, one tool process at a time."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6b import runner as level
from experiments.stage7a.runner import invoke
from experiments.stage7d.measure import version
from experiments.stage8b.simulation.runner import events
from experiments.stage8c.simulation import trace
from experiments.stage46e.__main__ import FAULTS
from experiments.stage46e.oracle import Calendar
from experiments.stage46i.__main__ import mistakes
from experiments.stage46i.oracle import generate

from .hardware import forwarding, hardware
from .project import BASE, CROSSINGS, LEVEL, NAMES, TABLES, archive, export, prepare
from .ram import probe
from .units import units


def stimuli(c):
    if c in TABLES:
        rows, counts = generate(c)
        counts.pop("sha256")
        return rows, counts
    if c in CROSSINGS:
        return Calendar(c).run()
    return LEVEL.events, dict(events=len(LEVEL.events))


def simulate(work, cmd, c, rows, first=None):
    if c in TABLES:
        events(work, cmd, rows, c.ports[1], expected=first)
        return
    path = work / "steps.jsonl"
    path.write_text("".join(json.dumps(dict(inputs=i, expect=e)) + "\n" for i, e in rows))
    result = invoke(work, cmd, "--events", path.name, "--batch-size", "127", timeout=90)
    if c == LEVEL and not first:
        level.verify_sim(replace(c, events=rows), result, True, False)
    else:
        trace(result, c, rows, False, first)


def faults(c):
    if c in TABLES:
        for key, (member, old, new, first) in mistakes(c).items():
            if key == "policy":
                old, new = old + "(", new + "("
            yield key, NAMES[member], old, new, first
    elif c in CROSSINGS:
        for member, (old, new, *expected) in FAULTS.items():
            yield NAMES[member], NAMES[member], old, new, expected[c.reverse]
    else:
        yield "invert", "level_sync", "next held = data_in", "next held = !data_in", (6, "held_out", 1, 0)


def invalid(c):
    if c in TABLES:
        yield NAMES[c.member], "we, mask)", "we, we)", "E_TYPE"
    elif c in CROSSINGS:
        yield "async_queue", "async_fifo[W, D]", "async_fifo[W, 3]", "E_CHANNEL"
        yield "reset_ready", "low(rst_n)", "high(rst_n)", "E_RESET"
        for name in ("async_queue", "event_sync"):
            yield name, "reset async_sync low(rst_n)\n    channel", "reset none\n    channel", "E_CHANNEL"
    else:
        yield "level_sync", "drive seen_out = sampled", "drive seen_out = held", "E_CDC"


def exercise(compiler, old, c):
    rows, counts = stimuli(c)
    record = dict(inputs=counts, faults={}, refused=[])
    for mode in ("inline", "legacy", "trial"):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = prepare(work, compiler, old, c, mode)
            netmap = export(work, cmd, c, mode)
            simulate(work, cmd, c, rows)
            stats = hardware(work, c, mode, rows, None)
            record[mode] = dict(cost=stats, paths=netmap["paths"])
            if mode != "trial":
                continue
            require(stats == record["legacy"]["cost"], "changed implementation after migration")
            for key, member, before, after, first in faults(c):
                path = work / "lib/trial" / (member + ".xum")
                source = path.read_text()
                path.write_text(edit(source, before, after))
                prefix = rows[:first[0]]
                export(work, cmd, c, mode)
                simulate(work, cmd, c, prefix, first)
                hardware(work, c, mode, prefix, first)
                record["faults"][key] = first
                path.write_text(source)
                require(export(work, cmd, c, mode) == netmap, f"{member} stale map")
                simulate(work, cmd, c, prefix)
            for member, before, after, code in invalid(c):
                path = work / "lib/trial" / (member + ".xum")
                source = path.read_text()
                path.write_text(edit(source, before, after))
                result = invoke(work, cmd, "--emit", "sv", "-o", "invalid.sv")
                require(result.returncode == 1 and code + ":" in result.stderr
                        and not (work / "invalid.sv").exists(), f"{member} wanted {code}: {result.stderr}")
                record["refused"].append(result.stderr.strip())
                path.write_text(source)
            require(export(work, cmd, c, mode) == netmap, "stale output after refusal")
    print(c.top, counts, flush=True)
    return record


def projects(compiler):
    with TemporaryDirectory() as tmp:
        old = Path(tmp)
        archive(old)
        return {c.top: exercise(compiler, old, c) for c in (LEVEL, *TABLES, *CROSSINGS)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    model = args.model.resolve(strict=True)
    orc = args.orc.resolve(strict=True)
    tools = dict(xumi=version(compiler, "--version"), orc=version(orc, "--version"),
                 yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"))
    result = dict(baseline=BASE, tools=tools, units=units(compiler, orc), cases=projects(compiler),
                  forwarding=forwarding(compiler), hx1k=probe(compiler, model))
    args.json.write_text(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
