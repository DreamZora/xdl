"""Measure the native interpreter on identical stimulus and check new capacity."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..conv.edits.session import session
from ..n4a.edits.scale.cycles import pair
from ..n4b.scale import TOP, group, layout, project, stimulus, vectors
from ..n4b.scale.count import inventory, simulation_records
from ..n4b.scale.cycles import boundary, message
from ..n4b.scale.native import budget, run, simulate
from ..stage7d.measure import digest
from ..stage16.__main__ import measure
from ..stage16.session import retry


def capacity(work, base, new, n, full):
    graph, args = project(work, n)
    old_ir, _ = run(work, [base, *args, "--emit", "ir"])
    raw, _ = run(work, [new, *args, "--emit", "ir"])
    if old_ir != raw:
        raise ValueError(f"{n}: changed source IR")
    ir = json.loads(raw)
    stats, paths, _ = inventory(n, graph, ir)
    now = simulation_records(stats, paths, ir)
    if stats["names"] > 64 << 20 or (now > 1 << 20) != (n > 99):
        raise ValueError(f"{n}: unexpected limiting resource")
    row = dict(raw=stats["records"], names=stats["names"], charged=now,
               instances=stats["children"], sources={p.name: digest(p) for p in work.glob("*.xdl")},
               images={p.name: digest(p) for p in work.glob("*.hex")})
    for key, exe, records in [("base", base, stats["records"]), ("new", new, now)]:
        blocked = records > 1 << 20
        result = simulate(work, [exe, *args], n, n+6, refuse=blocked)
        if blocked and not result["diagnostic"].startswith("Fabric.xdl:1:8: E_TARGET: Fabric: simulation expansion"):
            raise ValueError("unrelated failure at boundary")
        row[key] = result
    if row["base"]["input"] != row["new"]["input"]:
        raise ValueError("stimulus changed between versions")
    if full:
        row["full"] = simulate(work, [new, *args], n)
    return row


def mutation(work, exe, n):
    msg = message(work, n) | dict(sim="vectors.jsonl")
    stimulus(work, n, 4)
    path = work / "Fabric.xdl"
    original = path.read_text()
    with session(work, exe, True) as warm:
        normal = pair(work, exe, warm, msg)
        path.write_text(group(TOP, layout(n), swap=True))
        failure = pair(work, exe, warm, msg, "E_MISMATCH")
        event = failure["diagnostic"]["event"]
        expected = list(vectors(n, 2))[1]["expect"]
        if ((event["index"], event["phase"], event["signal"]) != (2, "after", "y0")
                or (event["expected"], event["actual"]) != (expected["y0"], expected["y1"])
                or failure["trace"] != normal["trace"][:1]):
            raise ValueError(f"{n}: missing first difference")
        path.write_text(original)
        repaired = pair(work, exe, warm, msg)
        if (normal["trace"] != repaired["trace"] or normal["artifacts"] != repaired["artifacts"]
                or repaired["rebuilt"] != [TOP] or repaired["plan_reused"]):
            raise ValueError(f"{n}: repair drift")
        return failure["diagnostic"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "new", "base-probe", "new-probe", "orc", "json"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    budget()
    cli = dict(base=args.base.resolve(strict=True), new=args.new.resolve(strict=True))
    probes = dict(base=args.base_probe.resolve(strict=True), new=args.new_probe.resolve(strict=True))
    report = dict(cpus=sorted(os.sched_getaffinity(0)), rounds=1 if args.quick else 7,
                  compilers={k: digest(v) for k, v in cli.items()},
                  probes={k: digest(v) for k, v in probes.items()}, orc=digest(args.orc))
    for mode, exes in (("cli", cli), ("probe", probes)):
        with TemporaryDirectory() as tmp:
            report[mode] = measure(Path(tmp), exes, "88", report["rounds"], mode)
    if report["cli"]["input_sha256"] != report["probe"]["input_sha256"]:
        raise ValueError("different CLI/probe projects")
    for n in (89, 100, 99):
        with TemporaryDirectory() as tmp:
            report[str(n)] = capacity(Path(tmp), cli["base"], cli["new"], n, n == 99 and not args.quick)
        print(n, report[str(n)]["charged"], flush=True)
    for key, stop in (("base", 89), ("new", 100)):
        with TemporaryDirectory() as tmp:
            report["guard_"+key] = boundary(Path(tmp), cli[key], [stop-1, stop, stop-1], False)
    for name, binary, n in (("old_error", cli["base"], 88), ("new_error", cli["new"], 88),
                            ("former_limit_error", cli["new"], 89), ("largest_error", cli["new"], 99)):
        with TemporaryDirectory() as tmp:
            report[name] = mutation(Path(tmp), binary, n)
    if report["old_error"] != report["new_error"]:
        raise ValueError("changed first diagnostic")
    with TemporaryDirectory() as tmp:
        report["retry"] = retry(Path(tmp), args.orc.resolve(strict=True))
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
