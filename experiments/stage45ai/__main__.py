"""Regrade independent, archived first drafts with the 45a binaries."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import copytree, which
from tempfile import mkdtemp

from ..stage33b.__main__ import digest
from ..stage39c import require
from . import HERE, PARAMS, TASKS, prepare
from .grade import grade, public, style, submission
from .hardware import FORMATS, hardware


def negative(work, task, compiler):
    faults = [
        ("Qualifier.xdl", "length >= limit", "length > limit", 6),
        ("DualFilter.xdl", "pending_b: uint[bits(HOLD + 2)]", "pending_b: uint[bits(HOLD + 1)]", 6)
    ] if task[0] == "a" else [
        ("Charge.xdl", "= rush_q ?", "= rush ?", 7),
        ("Charge.xdl", "reg price_q: uint[bits(BASE + 1) + 1]", "reg price_q: uint[bits(BASE) + 1]", 7)
    ]
    results = {}
    for (file, old, new, p), label in zip(faults, ("timing", "width")):
        path = work/file
        text = path.read_text()
        require(text.count(old) == 1, "wrong injection site")
        path.write_text(text.replace(old, new))
        try:
            if label == "width":
                require(grade(task, 4, work, compiler)["passed"], "did not isolate width boundary")
            report = grade(task, p, work, compiler)
            require(not report["passed"] and "error" in report, report)
            results[label] = dict(parameter=p, error=report["error"].strip())
        finally:
            path.write_text(text)
    return results


def check(task, work, plain, typed):
    copytree(HERE/"answers"/task/"first", work)
    result = submission(task, work)
    result["style"] = style(task, work)
    result["public"] = public(task, work, typed)
    result["baseline"] = public(task, work, plain)
    cases = {str(p): grade(task, p, work, typed) for p in PARAMS}
    if task.endswith("plain"):
        require(cases == {str(p): grade(task, p, work, plain) for p in PARAMS},
                "unannotated answer changed across builds")
    else:
        require(result["baseline"]["exit"] == 1 and "E_SYNTAX" in result["baseline"]["diagnostic"],
                "expected rejection by frozen compiler without the feature")
    result["passed"] = bool(result["within_budget"] and not result["extra"] and result["style"]
                            and not result["public"]["exit"] and all(v["passed"] for v in cases.values()))
    result["cases"] = cases
    if result["passed"]:
        result["faults"] = negative(work, task, typed)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("target/p45a"))
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--candidate", type=Path, help="regrade using a newer local-type compiler")
    parser.add_argument("--packet", choices=TASKS)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.packet:
        if not args.out:
            parser.error("--packet requires --out")
        prepare(args.packet, args.out)
        return
    if args.out:
        parser.error("--out applies to --packet")
    base = args.base.resolve(strict=True)
    root = Path(mkdtemp(prefix="ai-", dir=base))
    print(root, flush=True)
    plain = base/"plain"
    typed = (args.candidate or base/"experimental-local-types").resolve(strict=True)
    inputs = {k: Path(which(k)) for k in ("iverilog", "vvp", "yosys")}
    programs = {"plain": plain, "candidate": typed}
    results = dict(compilers={k: digest(v) for k, v in programs.items()},
                   tools={k: digest(v) for k, v in inputs.items()}, answers={})
    require(len(set(results["compilers"].values())) == 2, "missing frozen baseline or candidate")
    jobs = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for task in TASKS:
            row = check(task, root/task, plain, typed)
            results["answers"][task] = row
            print(task, row["passed"], sum(v["cycles"] for v in row["cases"].values()), flush=True)
            if row["passed"]:
                for p in PARAMS:
                    row["cases"][str(p)]["hardware"] = {}
                    for fmt in FORMATS:
                        jobs[task, p, fmt] = pool.submit(hardware, root/task, task, p, typed, fmt)
        for (task, p, fmt), job in jobs.items():
            results["answers"][task]["cases"][str(p)]["hardware"][fmt] = job.result()
    require(results["compilers"] == {k: digest(v) for k, v in programs.items()}, "compiler changed")
    (root/"results.json").write_text(json.dumps(results, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        print("different builds", results.pop("compilers") != prior.pop("compilers"))
        require(results == prior, "changed response, evidence or tool")
    require(all(row["passed"] for row in results["answers"].values()), "first draft failed")


if __name__ == "__main__":
    main()
