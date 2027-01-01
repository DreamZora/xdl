"""Run the sealed system through isolated producers and unrelated RTL receivers."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import traceback

from experiments.evidence_output import new_report, save_report
from experiments.stage78lang import require
from . import conveyor, delivery, feedback, project, review, witness
from .oracle import HERE
from .physical.__main__ import check_native, source_inputs
from .receiver.check import check as receiver
from .system import artifacts, capacity, crossed, fixtures, prepare, replace, replay


def audit_leaf(compiler, work, engine):
    work.mkdir()
    source_inputs(work)
    return check_native(compiler, work, engine)


def extension(case, cmd, engine, rows, designs, swapped):
    # Isolate one change to the charging rule from the later routing edit.
    with replace(case / "weigh.xum", (case / "original/weigh.xum").read_text()):
        old = replay(cmd, engine, "gross", rows["gross"])
        designs["original"] = artifacts(cmd, "gross")
        unimplemented = replay(cmd, engine, "net", rows["net"], fault=("amount", 52, 61))
    with replace(case / "dispatch.xum", swapped):
        require(replay(cmd, engine, "gross", rows["gross"]) == old, "gross rule cannot see tares")
        wrong = replay(cmd, engine, "net", rows["net"], fault=("amount", 52, 58))
        designs["swapped"] = artifacts(cmd, "net")
    restored = {name: replay(cmd, engine, name, table) for name, table in rows.items()}
    require(old == restored["gross"], "optional charging changed gross shipments")
    return dict(original=old, missing_extension=unimplemented, crossed=wrong, restored=restored)


def refactor(case, cmd, engine, rows, designs):
    hand = conveyor.reviewed(cmd)
    room = capacity(cmd, case, engine, 3)
    site = case / conveyor.PATH
    # Generation must not use the handwritten reference as a source or a template.
    original = site.read_text()
    site.unlink()
    try:
        site.write_text(conveyor.emit(cmd))
        require(site.read_text() != original, "did not replace the handwritten path")
        require(conveyor.reviewed(cmd) == hand and capacity(cmd, case, engine, 3) == room,
                "typed route altered the design")
        rejected = conveyor.reject(case, cmd, engine, rows["net"])
        recovered = {}
        for name, table in rows.items():
            recovered[name] = replay(cmd, engine, name, table)
            designs["generated_"+name] = artifacts(cmd, name)
    finally:
        site.write_text(original)
    return dict(structure=hand, accepted_before_stall=room, rejected=rejected, restored=recovered)


def run(compiler, engine, root, out):
    out.mkdir()
    checks, failures = {}, []

    def check(name, task, *args, **options):
        print(f"{engine}: {name}", flush=True)
        try:
            checks[name] = task(*args, **options)
        except Exception as error:
            # Preserve failures in one subsystem without suppressing the other independent checks.
            failures.append(name)
            checks[name] = dict(status="failed", detail=str(error)[:2000])
            traceback.print_exc()

    rows = fixtures()
    case, cmd = prepare(compiler, root / "producer")
    designs = {}
    swapped = crossed((case / "dispatch.xum").read_text())
    check("witness", witness.check, compiler, cmd, case, engine, out, swapped)
    check("physical_fixture", audit_leaf, compiler, root / "leaf", engine)
    check("receiver", receiver, compiler, root / "receiver", engine)
    check("extension", extension, case, cmd, engine, rows, designs, swapped)
    check("context", review.context, case, cmd, swapped)
    check("incremental", review.incremental, case, cmd, engine, rows["net"])

    def inputs():
        for name in rows:
            designs[name] = artifacts(cmd, name)
        return list(rows)

    check("inputs", inputs)
    if "inputs" not in failures:
        check("project", project.check, case, cmd, rows, engine, designs)
    check("feedback", feedback.check, cmd, case, engine)
    check("refactor", refactor, case, cmd, engine, rows, designs)
    kit = root / "receiver/producer"
    for name, rtl in designs.items():
        config = "gross" if name in ("original", "gross", "generated_gross") else "net"
        check("rtl_"+name, delivery.check, root / "external" / name, kit, rtl, rows[config],
              swapped=name == "swapped")

    def equivalent():
        for name in rows:
            require(checks["extension"]["restored"][name] == checks["refactor"]["restored"][name],
                    "handshake schedule changed")
            require(checks["rtl_"+name] == checks["rtl_generated_"+name],
                    (name, checks["rtl_"+name], checks["rtl_generated_"+name]))
        return list(rows)

    if not failures:
        check("equivalent", equivalent)
    return dict(engine=engine, failures=failures, checks=checks)


def tool(*cmd):
    result = subprocess.run(cmd, text=True, capture_output=True, check=True, timeout=30, cwd=HERE)
    return result.stdout.strip().splitlines()[0]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--engine", choices=("interpreter", "orc"), default="interpreter")
    mode.add_argument("--jit", type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    engines = {args.engine: args.compiler}
    if args.jit:
        engines["orc"] = args.jit
    out = args.out.absolute()
    out.mkdir(parents=True)
    revision = tool("git", "rev-parse", "HEAD")
    environment = dict(revision=revision, icarus=tool("iverilog", "-V"), yosys=tool("yosys", "-V"))
    reports, failures = {}, []
    for engine, compiler in engines.items():
        location = out / engine
        try:
            with TemporaryDirectory() as scratch:
                report = run(compiler.resolve(strict=True), engine, Path(scratch), location)
        except Exception as error:
            traceback.print_exc()
            report = dict(engine=engine, failures=["system"], detail=str(error)[:2000])
        location.mkdir(exist_ok=True)
        report.update(environment)
        save_report(new_report(location / "checks.json"), json.dumps(report, indent=2)+"\n")
        if report["failures"]:
            failures.append((engine, report["failures"]))
        else:
            reports[engine] = report["checks"]
    require(not failures, failures)
    baseline = reports[args.engine]
    for candidate in list(reports.values())[1:]:
        for key in ("receiver", "extension", "refactor", "rtl_gross", "rtl_net"):
            require(candidate[key] == baseline[key], ("engine discrepancy", key))
        require(candidate["feedback"] == baseline["feedback"] | {"engine": "orc"},
                "different feedback or reduction between engines")
    result = dict(**environment, status="passed", engines=list(engines), scope="system_and_receivers",
                  checks={key: f"{key}/checks.json" for key in reports},
                  accounting=baseline["extension"]["restored"],
                  evidence="boardless implementation runs separately")
    text = json.dumps(result, indent=2)+"\n"
    save_report(new_report(out / "summary.json"), text)
    print(text, end="")


if __name__ == "__main__":
    main()
