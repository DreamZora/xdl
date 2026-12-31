"""Verify the split-channel peripheral with a deterministic host and real engine."""
import argparse
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...stage5.runner import edit
from ...stage7a.runner import check_hierarchy, invoke, success
from ...stage7d.measure import digest, version
from ...stage8b.simulation.trace import compare, stimuli
from . import GRAPH, INPUTS, OUTPUTS, SOURCE, stage_sources
from .audit import check
from .hardware import verify
from .host import FIRST, VECTORS, schedule

CHANGES = {
    "accept_under_b": ("!have_aw & !pending_b", "!have_aw"),
    "start_unloaded": ("control & idle & loaded", "control & idle"),
    "lose_w_mask": ("have_w ? held_mask : wstrb", "wstrb"),
    "pixel_mask": ("pixel_tail ? (mask == 1)", "pixel_tail ? full"),
    "duplicate_start": ("control & idle & loaded", "control & loaded"),
    "early": ("busy & engine.finished", "busy & (engine.finished | (engine.store & (engine.store_index == 174)))"),
    "wrong_tag": ("finish ? configured : completed", "finish ? total : completed"),
    "stale": ("let index_ok = done", "let index_ok = (done | (idle & (total != 0)))"),
}


def mutations(work, command, case):
    top = work/command[1]
    original = top.read_text()
    result = {}
    if FIRST.keys() != CHANGES.keys():
        raise ValueError("missing source mutation")
    try:
        for name, (src, bad) in CHANGES.items():
            top.write_text(edit(original, src, bad))
            first = FIRST[name]
            # Stop immediately after the intended mismatch, before a broken
            # start gate could consume further uninitialized memory words.
            prefix = SimpleNamespace(vectors=case.vectors[:first[0]])
            (work/"prefix.jsonl").write_text(runner.vectors_text(prefix))
            proc = invoke(work, command, "--sim", "prefix.jsonl", "--batch-size", "64", timeout=120)
            diagnostic = runner.check_fault(proc, command, case, first)
            result[name] = dict(line=original[:original.index(src)].count("\n")+1,
                                diagnostic=diagnostic, first_difference=first)
    finally:
        top.write_text(original)
    return result


def events(work, command, rows):
    def known(values):
        return {k: dict(value=values[k], known=(1 << w)-1) for k, w in OUTPUTS.items()}
    masked = [dict(inputs=p, before=known(before) if i else None, after=known(after))
              for i, (p, after, before) in enumerate(rows)]
    (work/"events.jsonl").write_text(stimuli(masked))
    text = success(invoke(work, command, "--events", "events.jsonl", "--known-bits", timeout=180))
    diff = compare(masked, OUTPUTS, text)
    if diff is not None:
        raise ValueError(f"incorrect known bits or values: {diff}")
    return dict(events=2*len(rows), checked=2*len(rows)-1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--quick", action="store_true", help="skip hardware")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc and args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in (binary, orc, SOURCE):
        parser.error("choose a separate output")
    host = schedule()
    with TemporaryDirectory(prefix="xumi-n4a-device-") as tmp:
        work = Path(tmp)
        files = stage_sources(work)
        command = [binary, files[0].name, *[a for p in files[1:] for a in ("--lib", p.name)]]
        case = runner.interface(SimpleNamespace(SOURCES=files, INPUTS=INPUTS, OUTPUTS=OUTPUTS), host.rows)
        vectors = work/"vectors.jsonl"
        vectors.write_text(runner.vectors_text(case))
        if digest(vectors) != VECTORS:
            raise ValueError("host trace changed")
        check_hierarchy(json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"], GRAPH)
        report = dict(compiler=digest(binary), tools=dict(interpreter=version(binary, "--version")),
                      samples=len(host.rows), vectors_sha256=VECTORS, boundaries=host.boundaries,
                      sources={p.name: digest(p) for p in files}, orc="not_run")
        observed = runner.simulation(work, command, "interpreter", host.rows)
        report["observed"] = check(observed, host.boundaries)
        report["levels"] = events(work, command, host.rows)
        if orc:
            proc = invoke(work, [orc, *command[1:]], "--sim", vectors.name, "--engine", "orc", timeout=120)
            if (proc.returncode != 1 or proc.stdout
                    or "E_TARGET: LLVM ORC does not support memory pixels" not in proc.stderr):
                raise ValueError(f"unexpected ORC status: {proc.stderr[:300]}")
            report["orc"] = dict(compiler=digest(orc), diagnostic=proc.stderr.strip(), samples=0)
        report["faults"] = mutations(work, command, case)
        print("ConvDevice", len(host.rows), "samples,", len(report["faults"]), "faults PASS", flush=True)
        if not args.quick:
            report["tools"].update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                                   vvp=version("vvp", "-V"))
            report["hardware"] = verify(work, command, host.rows, args.jobs)
        if digest(binary) != report["compiler"] or any(digest(p) != report["sources"][p.name] for p in files):
            raise ValueError("compiler or staged hardware changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
