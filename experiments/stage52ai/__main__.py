"""Prepare isolated edit prompts and grade immutable first drafts independently."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import which
from tempfile import mkdtemp

from ..stage33b.__main__ import digest
from ..stage39c import require
from ..stage52.fixtures import copy_fixture
from ..stage45ai.hardware import FORMATS
from . import HERE, TASKS, WIDTHS, prepare
from .grade import grade, public, submission, template
from .hardware import hardware


def assess(task, packet, work, candidate, baseline, budget):
    copy_fixture(packet, work)
    record = submission(task, work, budget)
    record["public"] = public(task, work, candidate)
    record["baseline"] = public(task, work, baseline)
    cases = {str(w): grade(task, work, candidate, w) for w in WIDTHS}
    if task.endswith("plain"):
        before = {str(w): grade(task, work, baseline, w) for w in WIDTHS}
        record["unchanged"] = all(
            (v["passed"], v.get("trace")) == (before[k]["passed"], before[k].get("trace"))
            for k, v in cases.items())
        require(record["unchanged"], "plain method changed")
    else:
        record["unchanged"] = False
    record["cases"] = cases
    record["passed"] = bool(record["within_budget"] and not record["extra"] and record["method"]
                            and not record["public"]["exit"] and all(v["passed"] for v in cases.values()))
    return record


def check_templates(root, candidate, baseline):
    results = {}
    for task in TASKS:
        path = root/(task+"-start")
        prepare(task, path)
        results[task] = {str(w): template(task, path, candidate, w) for w in WIDTHS}
        if task.endswith("plain"):
            compare = {str(w): template(task, path, baseline, w) for w in WIDTHS}
            require(compare == results[task], "original compiler behavior changed on plain template")
        else:
            failure = public(task, path, baseline)
            require(failure["exit"] == 1 and "E_" in failure["diagnostic"], failure)
    for kind in "ab":
        for w in WIDTHS:
            for field in ("original", "unmodified"):
                normal = results[kind+"-plain"][str(w)][field]
                native = results[kind+"-native"][str(w)][field]
                for k in ("trace", "vectors"):
                    require(normal.get(k) == native.get(k), "different paired baseline")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", choices=TASKS)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.packet:
        if not args.out:
            parser.error("--packet needs a new --out path")
        prepare(args.packet, args.out)
        return
    if not args.candidate or not args.baseline:
        parser.error("set --candidate and --baseline")
    candidate, baseline = (x.resolve(strict=True) for x in (args.candidate, args.baseline))
    if args.out:
        root = args.out.resolve()
        root.mkdir(parents=True)
    else:
        Path("target").mkdir(exist_ok=True)
        root = Path(mkdtemp(dir="target", prefix="stage52ai-")).resolve()
    print(root, flush=True)
    programs = {"candidate": candidate, "baseline": baseline}
    identities = {k: digest(v) for k, v in programs.items()}
    require(len(set(identities.values())) == 2, "different compiler builds required")
    originals = check_templates(root, candidate, baseline)
    report = dict(compilers=identities, templates=originals, answers={})
    if args.preflight:
        (root/"templates.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
        print("template and rejection checks complete")
        return
    report["tools"] = {k: digest(Path(which(k))) for k in ("iverilog", "vvp", "yosys")}
    jobs = {}
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for task in TASKS:
            entries = report["answers"][task] = {}
            for label, seconds in (("first", 300), ("repair", 120)):
                packet = HERE/"answers"/task/label
                if label == "repair" and not packet.exists():
                    continue
                if label == "repair":
                    require(entries["first"]["public"]["exit"] != 0, "repair without compile failure")
                work = root/(task+"-"+label)
                record = entries[label] = assess(task, packet, work, candidate, baseline, seconds)
                print(task, label, record["passed"], flush=True)
                if record["passed"]:
                    for width in WIDTHS:
                        record["cases"][str(width)]["hardware"] = {}
                        for fmt in FORMATS:
                            jobs[task, label, width, fmt] = pool.submit(
                                hardware, work, task, width, candidate, fmt)
        for (task, label, width, fmt), job in jobs.items():
            case = report["answers"][task][label]["cases"][str(width)]
            case["hardware"][fmt] = job.result()
    require(identities == {k: digest(v) for k, v in programs.items()}, "compiler changed")
    (root/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        print("different builds", report.pop("compilers") != prior.pop("compilers"))
        require(report == prior, "changed answer, diagnostic, output or tool")


if __name__ == "__main__":
    main()
