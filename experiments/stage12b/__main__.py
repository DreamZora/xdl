"""Replay pre-registered public faults, then score static candidate paths."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments import fft, noc, video
from experiments.evidence_output import new_report, save_report
from experiments.example_history import ROOT as HISTORY
from experiments.mac_frames import oracle as frames
from experiments.noc.oracle import rows as network_rows
from experiments.round4 import repair
from experiments.sortnet import oracle as sortnet
from experiments.stage5.runner import edit
from experiments.stage8b.simulation.trace import compare, stimuli
from experiments.video import oracle as pixels
from experiments.video.__main__ import FAULTS as VIDEO_FAULTS
from xumi_tools.trace import Graph, mismatch, word

ROOT = Path(__file__).resolve().parents[2]


def digest(data):
    return sha256(data).hexdigest()


def sources(files):
    return {name: digest(source.encode()) for name, source in files.items()}


def build(compiler, work, files):
    top, *libs = files
    cmd = [compiler, top, *(a for name in libs for a in ("--lib", name))]
    for name, source in files.items():
        (work/name).write_text(source)
    ir, mapping = (json.loads(subprocess.check_output([*cmd, "--emit", kind], cwd=work, timeout=30))
                   for kind in ("ir", "netmap"))
    if mapping["sources"] != sources(files):
        raise ValueError("netmap source snapshot mismatch")
    return cmd, Graph(ir, mapping)


def projects():
    # The archived traces depend on the explicit lane5 instance and its source line.
    faults = {
        "reverse_ties": ("Record.xdl", "cat(rank, tag)", "cat(rank ^ 7, tag)",
                         sortnet.FAULTS["reverse_ties"][-1]),
        "pad_leak": ("Sort8.xdl", "pad = size_in <= 5", "pad = size_in < 5",
                     sortnet.FAULTS["pad_leak"][-1]),
    }
    for name, spec, paths, edits in (
            ("fft", fft, fft.SOURCES, fft.FAULTS),
            ("sortnet", sortnet, [HISTORY / f for f in sortnet.SOURCES], faults)):
        rows, _ = spec.suite()
        yield name, paths, spec.OUTPUTS, edits, [
            dict(inputs=p, after=a, before=b if i else None) for i, (p, a, b) in enumerate(rows)]
    yield ("noc", [noc.DESIGN/f"{name}.xdl" for name in noc.GRAPH], noc.Fabric.ports[1],
           {k: (f"{file}.xdl", *rest) for k, (file, *rest) in noc.FAULTS.items()}, network_rows())
    yield "video", video.SOURCES, video.PORTS[1], VIDEO_FAULTS, pixels.suite()[0]
    yield ("mac_frames", [HISTORY / "examples/mac_frames" / f"{name}.xdl" for name in ("MacFrames", "CrcByte")],
           frames.OUTPUTS, {k: ("MacFrames.xdl", *v) for k, v in frames.FAULTS.items()}, list(frames.rows()))


def inspect(graph, first, edits, *, require=None):
    """The tracer never sees the patch, original design or fault name."""
    sample, phase, pin, want, got = first
    bit = ((want ^ got) & -(want ^ got)).bit_length() - 1
    query = dict(path=pin, sample=sample, phase=phase, expected=want, actual=got, bit=bit)
    short = graph.trace(**query)
    result = graph.trace(**query, history=3, limit=4096)

    def matches(trace):
        found = {}
        for row in trace["rows"]:
            d = row.get("driver")
            if d and d["line"] in edits.get(d["file"], ()):
                # Some edited lines contain multiple input pins or a whole concatenation.
                # Score only the relevant operand or field when the line alone is ambiguous.
                if require and d["file"] in require:
                    suffix, bits = require[d["file"]]
                    if not row["path"].endswith(suffix) or not int(row["bits"], 16) & bits:
                        continue
                found.setdefault(d["file"], f"#{row['id']} {row['path']} {row['sample']} "
                                 f"{row['phase']} {d['kind']} L{d['line']}")
        return found

    record = dict(first=list(first), bit=bit, edits=edits, default_matches=matches(short),
                  default_stops=short["stopped"], expanded_matches=matches(result),
                  rows=len(result["rows"]), stops=result["stopped"])
    if require:
        record["required_field"] = require
    return record, {(r["path"], r["sample"], r["phase"]) for r in result["rows"]}


def event_runs(compiler, work):
    for name, paths, widths, faults, rows in projects():
        files = {Path(p).name: (ROOT/p).read_text() for p in paths}
        for row in rows:
            for phase in ("before", "after"):
                if row[phase] is not None:
                    row[phase] = {pin: word(row[phase][pin], width) for pin, width in widths.items()}
        data = stimuli(rows)
        report = dict(samples=len(rows), stimulus=digest(data.encode()), sources=sources(files), faults={})
        for key in (None, *faults):
            variant = files.copy()
            if key:
                file, old, new, prediction = faults[key]
                source = files[file]
                line = source[:source.index(old)].count("\n") + 1
                variant[file] = edit(source, old, new)
                edits = {file: list(range(line, line + 1 + new.count("\n")))}
            cmd, graph = build(compiler, work, variant)
            text = subprocess.check_output([*cmd, "--events", "-", "--known-bits", "--batch-size", "64"],
                                           text=True, input=data, cwd=work, timeout=60)
            first = compare(rows, widths, text)
            if key is None:
                if first is not None:
                    raise ValueError(f"{name} unexpected baseline mismatch {first}")
                report["baseline"] = digest(text.encode())
                continue
            if first is None:
                raise ValueError(f"{name}/{key} escaped detection")
            sample, phase, pin, want, got = first
            # The 21 existing predictions contain fully known output words.
            numeric = sample, phase, pin, int(want, 2), int(got, 2)
            if (first if isinstance(prediction[3], str) else numeric) != prediction:
                raise ValueError(f"{name}/{key} unexpected first mismatch {first}")
            field = {
                "pad_leak": {"Sort8.xdl": [".lane5.pad", 1]},
                "reverse_ties": {"Record.xdl": [".item", 0x70]},
            }.get(key)
            record, reached = inspect(graph, numeric, edits, require=field)
            record["edited_source"] = digest(variant[file].encode())
            report["faults"][key] = record
            if name == "fft" and key in ("truncate", "wrong_scale"):
                record["scale_samples"] = sorted(s for p, s, _ in reached if p == "Fft4.scale")
                record["nearest"] = ("Fft4.sr.add_lane.nearest", 3, "before") in reached
            if name == "noc" and key == "advance":
                wire = graph.trace("Fabric.two.ready", sample, "before")
                if not any(r["path"] == "Fabric.ready" and r["bits"] == "0x2" for r in wire["rows"]):
                    raise ValueError("failed to resolve the changed ready bit")
        yield name, report


def repair_runs(compiler, work):
    for name in repair.MODULES:
        files = repair.material(name)
        fixed, edits = files.copy(), {}
        answer = repair.HERE/"answers"/f"{name}-plain"
        for path in (answer/"first").glob("*.xdl"):
            key = path.with_suffix(".xum").name
            fixed[key] = path.read_text()
            lines = zip(files[key].splitlines(), fixed[key].splitlines(), strict=True)
            edits[key] = [i for i, (a, b) in enumerate(lines, 1) if a != b]
        rows = list(repair.vectors(name, False))
        data = "".join(json.dumps(row)+"\n" for row in rows)
        cmd, _ = build(compiler, work, fixed)
        baseline = subprocess.check_output([*cmd, "--sim", "-"], text=True, input=data, cwd=work, timeout=30)
        if json.loads(baseline.splitlines()[-1]) != dict(status="ok", engine="interpreter",
                                                        checked=len(rows), samples=len(rows)):
            raise ValueError(f"{name} incomplete baseline")
        cmd, graph = build(compiler, work, files)
        run = subprocess.run([*cmd, "--sim", "-"], text=True, input=data, cwd=work,
                             capture_output=True, timeout=30)
        query = mismatch(run.stderr)
        if (run.returncode != 1 or len(run.stdout.splitlines()) != query["sample"] - 1
                or query != mismatch(json.loads((answer/"session.json").read_text())["feedback"])):
            raise ValueError(f"{name} changed public failure")
        first = tuple(query[k] for k in ("sample", "phase", "path", "expected", "actual"))
        field = {"Dot.xum": [".right", 1 << 16], "Tile.xum": [".lower.a", 255]} if name == "sign" else None
        record, reached = inspect(graph, first, edits, require=field)
        if name == "sign" and any(path.startswith("Tile.upper.") for path, _, _ in reached):
            raise ValueError("upper and lower instance paths aliased")
        if name == "bus" and any((f"Pair.{x}.valid", 3, "after") not in reached for x in ("aw", "w")):
            raise ValueError("missing sibling state")
        yield name, dict(samples=len(rows), stimulus=digest(data.encode()), baseline=digest(baseline.encode()),
                         sources=sources(files), corrected=sources(fixed), faults={"public": record})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    checksum = digest(compiler.read_bytes())
    reports = {}
    with TemporaryDirectory() as tmp:
        for run in (repair_runs, event_runs):
            for project, result in run(compiler, Path(tmp)):
                reports[project] = result
                for key, record in result["faults"].items():
                    print(project, key, *record["first"], record["rows"], record["expanded_matches"])
    if len(reports) != 9 or sum(len(r["faults"]) for r in reports.values()) != 25:
        raise ValueError("incomplete replay")
    if checksum != digest(compiler.read_bytes()):
        raise ValueError("compiler changed during replay")
    path = Path(__file__).with_name("results.json")
    if args.record:
        data = dict(compiler=checksum, reports=reports)
        save_report(args.record, json.dumps(data, sort_keys=True, indent=2) + "\n")
    if args.verify:
        previous = json.loads(path.read_text())
        if previous["compiler"] != checksum:
            print("compiler differs from archive", previous["compiler"])
        if previous["reports"] != reports:
            raise ValueError("baseline, first differences or trace results changed")
    print("compiler", checksum)


if __name__ == "__main__":
    main()
