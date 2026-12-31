"""Run the locked SampleHub project, independent traces and all hardware variants."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.project.build import build
from xumi_tools.project.manifest import library_flags, resolve

from ..r8.hardware.runner import tools
from ..stage7d.measure import digest
from . import PROJECT, coverage, hardware, reference, scenarios


def workspace(base, compiler, cases):
    project = base/"hub"
    shutil.copytree(PROJECT, project)
    manifest = project/"xumi.toml"
    tests = ["", "[tests]"]
    for name, rows in cases.items():
        (project/f"{name}.jsonl").write_text(coverage.encoded(rows))
        tests.append(f'{name} = "{name}.jsonl"')
    with manifest.open("a") as stream:
        stream.write("\n".join(tests)+"\n")
    unit = resolve(manifest, compiler=compiler)
    unit.verify_lock()
    if set(unit.units()) != {"capture", "storage", "@root"} or unit.library_paths() != {
            "sample.codec": "codec/entry.xum"}:
        raise ValueError("wrong package inputs")
    batches = []
    for state in ("rebuilt", "reused"):
        report = build(manifest, compiler, cache=base/"cache", locked=True, events=True).report
        if {u["state"] for u in report["units"].values()} != {state}:
            raise ValueError(f"expected {state} for all packages")
        root = report["units"]["@root"]
        if {k: v["checked"] for k, v in root["traces"].items()} != {k: len(v) for k, v in cases.items()}:
            raise ValueError("project did not check every event")
        bindings = report["bindings"]
        if {(r["source"], r["local"], r["path"]) for r in bindings} != {
            ("capture/Capture.xum", "Format", "codec/entry.xum"),
            ("storage/Latest.xum", "codec", "codec/entry.xum")
        }:
            raise ValueError("wrong sample.codec binding")
        batches.append(dict(bindings=bindings, traces=root["traces"], hashes=root["sha256"]))
    if batches[0] != batches[1]:
        raise ValueError("warm project artifacts changed")
    command = [compiler, unit.relative(unit.source)]
    for source in unit.libs:
        command.extend(["--lib", unit.relative(source)])
    command.extend(library_flags(unit.library_paths()))
    return project, command, batches[0] | dict(lock=digest(unit.lockfile))


FIRST = dict(endian=(20, "updated_value", 0xa55a, 0x5aa5), tag=(20, "reply_slot", 3, 2),
             mask=(26, "reply_value", 0x7744, 0x7766), dequeue=(20, "updated_lanes", 3, 1),
             collision=(20, "reply_value", 0, 0xa55a))


def run(base, compiler, quick, jobs, export=None):
    cases = reference.cases()
    report = coverage.review(cases)
    if export is not None:
        export.mkdir(parents=True)
        for name, rows in cases.items():
            (export/f"{name}.jsonl").write_text(coverage.encoded(rows))
    report["tools"] = dict(compiler_sha256=digest(compiler)) if quick else tools(compiler)
    project, cmd, report["project"] = workspace(base, compiler, cases)
    rows = [r for group in cases.values() for r in group]
    if scenarios.replay(project, cmd, rows) != (None, None):
        raise ValueError("incorrect or unknown output")
    print(len(cases), "locked traces,", len(rows), "known events", flush=True)
    directed = cases["directed"]
    report["rejections"] = scenarios.reject(base, cmd)
    unguarded = directed+cases["interrupt"]
    physical = scenarios.physical_words(unguarded)
    probe = base/"unguarded"
    report["unguarded"] = scenarios.unguarded(probe, cmd, unguarded, physical)
    report["unguarded"]["outputs"] = hardware.emit(probe, cmd, probe)["outputs"]
    report["faults"], report["hardware"] = {}, {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {}
        for name, fault in {"normal": None, **scenarios.FAULTS}.items():
            work = base/name if fault else project
            diff = None
            if fault:
                fault.inject(work)
                # Lock rejection and functional detection are separate experiments.
                scenarios.stale(work, compiler)
                diff, unknown = scenarios.replay(work, cmd, directed, fault=True)
                if unknown or diff != dict(zip(("event", "pin", "expected", "actual"), FIRST[name])):
                    raise ValueError(f"unexpected {name} fault: {diff} {unknown}")
                report["faults"][name] = dict(first=diff, lock="E_LOCK", source=digest(work/fault.path))
                print(name, diff, flush=True)
            artifacts = hardware.emit(work, cmd, work)
            if fault:
                report["faults"][name]["outputs"] = artifacts["outputs"]
            else:
                report["artifacts"] = artifacts
                for target in ("sv", "v"):
                    if artifacts["outputs"][target] != report["project"]["hashes"][target]:
                        raise ValueError(f"CLI and manifest disagree on {target}")
            if not quick:
                for target, file in hardware.FILES.items():
                    folder = work/target
                    folder.mkdir()
                    shutil.copyfile(work/file, folder/file)
                    tasks[pool.submit(hardware.replay, folder, target, directed if fault else rows,
                                      diff)] = f"{name}/{target}"
        if not quick:
            for target, file in hardware.FILES.items():
                folder = probe/target
                folder.mkdir()
                shutil.copyfile(probe/file, folder/file)
                tasks[pool.submit(hardware.replay, folder, target, unguarded, None, physical)] = f"unguarded/{target}"
        for task in as_completed(tasks):
            report["hardware"][tasks[task]] = task.result()
    if digest(compiler) != report["tools"]["compiler_sha256"]:
        raise ValueError("compiler changed during run")
    print(len(report["hardware"])*2, "hardware replays")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="omit Yosys and Icarus")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--export", type=Path, help="write six reference JSONL files in a new directory")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-stage31-") as tmp:
        report = run(Path(tmp), args.compiler.resolve(strict=True), args.quick, args.jobs, args.export)
    if args.compare:
        old = json.loads(args.compare.read_bytes())
        skip = {"tools", "hardware"} if args.quick else {"tools"}
        for key in (report.keys() | old.keys()) - skip:
            if old[key] != report[key]:
                raise ValueError(f"{key} changed relative to archive")
        print("matched archive")
    if args.save:
        args.save.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
