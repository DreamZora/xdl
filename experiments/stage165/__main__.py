"""Replay the old design, reference change and rollback using unpacked xumi programs."""
from argparse import ArgumentParser
from pathlib import Path
import json
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage72 import require
from .judge import verify
from .packets import HERE, DOMAINS, TASKS, prepare
from .trial import design


def isolated(exe, static, domain, task):
    project = HERE / domain
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        spec = prepare(project, task, work)
        run = isolated_run(work, exe, runtime=() if static else RUNTIME)
        plan = json.loads((work / "review.json").read_text())
        test, = plan["tests"]
        mode = "--sim" if "sim" in test else "--events"
        expected = len((work / "public.jsonl").read_text().splitlines())
        invocation = design(spec, Path("origin"), work)
        command = ["assist", *invocation, "--review", "review.json", "--path", spec["path"]]
        baseline = run(*command)
        (work / "snapshot.json").write_bytes(baseline)
        preview = [*command, "--baseline", "snapshot.json", "--full"]
        for name in spec["edit"]:
            preview.extend(["--replace", f"origin/{name}=draft/{name}"])

        def check(status):
            report = json.loads(run(*preview, status=status))["review"]
            require(report["selection"]["scope"] == "full", report["selection"])
            require(report["status"] == ("checked" if status == 0 else "rejected"),
                    report["status"])
            result = report["tests"][test["name"]]
            budget = report["budget"]["violations"]
            wiring = report["wiring"]["status"]
            if status and task != "refactor":
                diag = result["diagnostic"]
                require(diag["code"] == "E_MISMATCH", diag)
                first = diag["event"]
                return {key: first[key] for key in ("index", "phase", "signal", "expected", "actual")}
            require(result["checked"] == expected and result["status"] == "passed", result)
            if status:
                require(budget or wiring == "failed", (domain, task))
                return dict(wiring=wiring, violations=budget)
            require(wiring == "matched" and not budget, report["wiring"])
            return dict(checked=expected, limits=plan["limits"], wiring=wiring)

        problem = check(1)
        for name in spec["edit"]:
            solution = project / task / "solution" / name
            if solution.exists():
                (work / "draft" / name).write_bytes(solution.read_bytes())
        corrected = check(0)
        cmd = [*design(spec, Path("draft"), work), mode, "public.jsonl"]
        for engine in (("interpreter", "orc") if static else ("interpreter",)):
            trace = run(*cmd, "--engine", engine)
            summary = json.loads(trace.splitlines()[-1])
            require(summary["engine"] == engine and summary["checked"] == expected, summary)
        for name in spec["edit"]:
            (work / "draft" / name).write_bytes((work / "origin" / name).read_bytes())
        require(check(1) == problem and run(*command) == baseline, (domain, task, "rollback"))
        return dict(start=problem, corrected=corrected, rollback=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    summary = {}
    for domain in DOMAINS:
        for task in TASKS:
            public = isolated(exe, args.static_orc, domain, task)
            result = verify(exe, domain, task, HERE / domain / task / "solution",
                            orc=args.static_orc, hardware=args.hardware)
            require(result["ok"], result)
            summary[f"{domain}/{task}"] = dict(public=public, private=result["checks"])
            print(domain, task, public)
    if args.report:
        args.report.write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
