"""Independent holdout 1. Preserve all first differences and direct rejections."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...round2.known.observe import observe, references
from ...round2.resources.report import TARGETS, attach, changes, collect, lineage
from ...round2.resources.runner import compare
from ...stage7a.runner import invoke, success
from ...stage7d.measure import version
from ...stage8b.simulation.trace import samples, stimuli
from ...stage8b.storage.rtl import bits
from . import Case, SOURCE, ROOT, FAULTS
from .hardware import verify
from .migrate import MESSAGE, expand, probe
from .oracle import rows


def refuse(work, binary, source):
    extra = source.replace("        let a0 =", "        port second = read_now(notes_b, rb)\n        let a0 =")
    (work / SOURCE.name).write_text(extra)
    errors = []
    for target in ("ir", *TARGETS):
        p = invoke(work, [binary, SOURCE.name], "--emit", target)
        if (p.returncode != 1 or p.stdout
                or not p.stderr.startswith("Allocator.xum:26:23: E_RAM: duplicate read port for notes_b")):
            raise ValueError(f"extra read {target}: {p.stderr}")
        errors.append(p.stderr.strip())
    if len(set(errors)) != 1:
        raise ValueError("inconsistent duplicate-port diagnostic")
    return errors[0]


def check_events(work, binary, ref, expected, key):
    widths = Case.ports[1]
    result = {}
    for detailed in (False, True):
        args = [binary, SOURCE.name, "--events", "events.jsonl"]
        if detailed:
            args.append("--known-bits")
        text = success(invoke(work, args))
        first = observe(text, ref, widths, detailed)
        if detailed:
            got = None
            if first:
                name = first["pin"]
                got = (first["sample"], first["phase"], name,
                       bits(first["expected"], widths[name]), bits(first["actual"], widths[name]))
            if got != expected:
                raise ValueError(f"{key} masked first = {got}, expected {expected}")
        elif (first is None) != (expected is None or key == "lost_bit"):
            raise ValueError(f"{key} plain first = {first}")
        result["bits" if detailed else "plain"] = dict(bytes=len(text.encode()), first=first)
    return result


def snapshot(work, binary, warm, text, previous):
    files = {SOURCE.name: text}
    (work / SOURCE.name).write_text(text)
    art = compare(work, binary, warm, MESSAGE, {Case.top})
    hashes, report = collect(art, files, {}, {})
    if collect(art, files, {}, {}, False) != (hashes, None):
        raise ValueError("report enabled changed hardware")
    if previous:
        diff = changes(previous, report)
        if lineage(diff, report)["rebuilt"] != [Case.top] or any(diff["delta"].values()):
            raise ValueError("incorrect dependency or storage delta")
        for target in (*TARGETS, "netmap"):
            try:
                collect(art | {target: previous["artifacts"][target]}, files, {}, {})
            except ValueError as exc:
                if "stale input" not in str(exc):
                    raise
            else:
                raise ValueError(f"accepted stale {target}")
    else:
        forged = deepcopy(art)
        forged["netmap"]["definitions"][Case.top]["memories"]["notes_b"]["source"]["line"] -= 1
        try:
            collect(forged, files, {}, {})
        except ValueError as exc:
            if "wrong source attribution: Allocator.notes_b" not in str(exc):
                raise
        else:
            raise ValueError("accepted another bank's source location")
    return art, report


def run(binary, quick, orc):
    original = json.loads((ROOT / "first.json").read_text())
    reproduced = probe(binary)
    if original | {"compiler": reproduced["compiler"]} != reproduced:
        raise ValueError("first migration result changed")
    vector = list(rows())
    source, _ = expand()
    ref = references(vector, Case.ports[1])
    report = dict(samples=len(vector), compiler=reproduced["compiler"], cases={}, hardware=not quick,
                  orc="unchecked")
    if not quick:
        report["tools"] = {tool: version(tool, "-V") for tool in ("yosys", "iverilog", "vvp")}
    with TemporaryDirectory(prefix="xumi-allocation-") as tmp:
        work = Path(tmp)
        report["duplicate"] = refuse(work, binary, source)
        (work / "events.jsonl").write_text(stimuli(vector))
        (work / SOURCE.name).write_text(source)
        if orc:
            (work / "samples.jsonl").write_text(samples(vector))
            p = invoke(work, [orc, SOURCE.name], "--sim", "samples.jsonl", "--engine", "orc")
            expected = ("Allocator.xum:12:13: E_TARGET: LLVM ORC does not support memory notes_a. "
                        "Use the interpreter (end column 20)")
            if p.returncode != 1 or p.stdout or p.stderr.strip() != expected:
                raise ValueError(f"unexpected ORC result: {p.stderr}")
            report["orc"] = p.stderr.strip()
        previous = None
        with session(work, binary) as warm:
            for key in ("base", *FAULTS, "restore"):
                if key in FAULTS:
                    old, new, expected = FAULTS[key]
                    if source.count(old) != 1:
                        raise ValueError(f"{key}: not a single-site mutation")
                    text = source.replace(old, new)
                else:
                    text, expected = source, None
                art, live = snapshot(work, binary, warm, text, previous)
                if key == "restore":
                    if art != base:
                        raise ValueError("failed to restore original artifacts")
                    break
                if key == "base":
                    base = art
                events = check_events(work, binary, ref, expected, key)
                result = dict(estimate=live["estimate"], outputs=live["outputs"], events=events)
                if key in FAULTS:
                    result["edited_line"] = source[:source.index(old)].count("\n") + 1
                if not quick:
                    measured = {}
                    for target in TARGETS:
                        try:
                            measured[target] = verify(work, target, art[target], vector, expected)
                        except Exception as exc:
                            raise RuntimeError(f"{key}/{target}: {exc}") from exc
                    result["synthesis"] = attach(live, Case.top, Case.top, live["outputs"], measured)
                report["cases"][key] = result
                previous = live | {"artifacts": art}
    return report


def check(report, quick, orc):
    """Keep archived diagnostics and costs strict. Executable IDs vary by build."""
    expected = json.loads((ROOT / "results.json").read_text())
    expected["compiler"] = report["compiler"]
    if not orc:
        expected["orc"] = "unchecked"
    if quick:
        expected.pop("tools")
        expected["hardware"] = False
        for item in expected["cases"].values():
            item.pop("synthesis")
    if report != expected:
        raise ValueError("different holdout result, inspect --json against results.json")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--json", type=Path)
    cli.add_argument("--check", action="store_true", help="compare to the original archive")
    args = cli.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick,
                 args.orc.resolve(strict=True) if args.orc else None)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.check:
        check(report, args.quick, args.orc)
    print(f"Allocator: {report['samples']} cycles, 6 masked hits, 1 plain miss, "
          f"{0 if args.quick else 56} hardware replays, ORC {'E_TARGET' if args.orc else 'unchecked'}")


if __name__ == "__main__":
    main()
