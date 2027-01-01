"""Actions only: preflight author cases or score the received bytes on the same build."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import os
from pathlib import Path
import platform
import re
import subprocess
from time import monotonic_ns
import traceback

from ...evidence_output import new_report, save_report
from ...stage183ai.host import encode, envelope
from . import protocol, transport
from .audit import audit

SKILL = Path(".agents/skills/xumi")
LAYERS = ("start", "solution", "mutant")


def score(suite, exe, task, files, queued):
    begin = monotonic_ns()
    if files.keys() != task.start.keys():
        raise ValueError("submission does not match assigned project files")
    changed = sorted(k for k, v in files.items() if v != task.start[k])
    hunks = sum(
        op != "equal" for name in changed
        for op, *_ in SequenceMatcher(None, task.start[name].splitlines(keepends=True),
                                     files[name].splitlines(keepends=True), autojunk=False).get_opcodes()
    )
    public = suite.assess(exe, task, files.copy(), 0)
    boundary = monotonic_ns()
    hidden = [suite.assess(exe, task, files.copy(), i) for i in (1, 2)]
    independent = dict(ok=all(c["ok"] for c in hidden), cases=hidden)
    result = dict(public=public, independent=independent, scope=public["scope"], changed=changed,
                  hunks=hunks, queue_ns=begin - queued, public_ns=boundary - begin,
                  oracle_ns=monotonic_ns() - boundary)
    protocol.check_score(result)
    return result


def validate(task, records):
    for layer in LAYERS:
        result = records[layer]
        cases = [result["public"], *result["independent"]["cases"]]
        if not result["scope"]:
            raise ValueError(f"{layer}: outside the permitted edit area")
        if layer == "start":
            if all(case["ok"] for case in cases):
                raise ValueError("starter does not expose the requested change")
        elif layer == "solution":
            if not all(case["ok"] for case in cases) or not result["changed"]:
                raise ValueError("reference solution does not pass independently")
        elif (not all(c["compiled"] for c in cases) or not cases[0]["ok"]
              or not any(task.fault in c["failures"] for c in cases[1:])):
            raise ValueError("incorrect solution must compile, pass publicly and fail the specified hidden check")


def preflight(suite, exe, task, records):
    # Extract public material before evaluating the solution or mutant.
    public = suite.material(exe, task)
    if not all(isinstance(public[k], str) and public[k].strip() for k in ("prompt", "inputs", "context")):
        raise ValueError("expected the task, public inputs and native context")
    if public["extra"]:
        transport.check_files(public["extra"])
    protocol.check_tools(public["tools"], required=True)
    records.update(context_tools=public["tools"], fault=task.fault)
    for layer in LAYERS:
        files = getattr(task, layer)
        transport.check_files(files)
        records[layer] = score(suite, exe, task, files, monotonic_ns())
    validate(task, records)
    info = {k: public[k] for k in ("prompt", "inputs", "context", "extra")}
    verdict = records["start"]["public"]
    return dict(info, start=task.start, public=verdict["error"] or "通过")


def frozen_inputs(candidate, revision):
    if not isinstance(candidate, str) or not re.fullmatch("[0-9a-f]{64}", candidate):
        raise ValueError("suite.FROZEN must identify the complete candidate commit")
    subprocess.run(["git", "merge-base", "--is-ancestor", candidate, revision], check=True)
    # The suite itself is recorded after freeze; neither its author nor a CI
    # change may substitute a new compiler, grading protocol or public skill.
    paths = [
        "Cargo.toml", "Cargo.lock", "build.rs", "src", "stdlib", "extensions", ".agents/skills/xumi",
        ".github/workflows/ci.yml", "experiments/stage196ai/host", "experiments/stage196ai/README.md",
        "experiments/stage183ai", "experiments/evidence_output.py", "experiments/stage133bind/sandbox.py",
    ]
    subprocess.run(["git", "diff", "--exit-code", "--stat", candidate, revision, "--", *paths], check=True)
    return dict(candidate=candidate, paths=paths)


def prepare(suite, exe, out, revision, run):
    identity = dict(revision=revision, prepare=run)
    report = dict(identity, passed=False, tasks={})
    try:
        report["freeze"] = frozen_inputs(suite.FROZEN, revision)
        report["environment"] = dict(
            platform=platform.platform(), python=platform.python_version(),
            xumi=subprocess.check_output([exe, "--version"], text=True, timeout=20).strip(),
        )
        report["examples"] = suite.examples(exe)
        if not isinstance(report["examples"], dict) or not report["examples"]:
            raise ValueError("missing example checks")
        tasks = suite.tasks()
        if tasks.keys() != protocol.KINDS.keys():
            raise ValueError("expected D1 through D6 and P1 through P6")
        deliveries = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {}
            for name, task in tasks.items():
                row = report["tasks"][name] = {}
                jobs[name] = pool.submit(preflight, suite, exe, task, row)
            for name, job in jobs.items():
                try:
                    deliveries[name] = job.result()
                except Exception:
                    report["tasks"][name]["failure"] = traceback.format_exc()
        if deliveries.keys() != tasks.keys():
            raise ValueError("reference checks failed; inspect ai196-preflight")
        if sum(len(t["solution"]["changed"]) > 1 for t in report["tasks"].values()) < 6:
            raise ValueError("expected at least six multi-file reference edits")
        schedule = protocol.assignments()
        packets = []
        for slot in schedule.values():
            packet = dict(slot, **deliveries[slot["task"]])
            if slot["arm"] == "explicit":
                packet["context"] = ""
            packets.append(packet)
            for layer in LAYERS:
                files = getattr(tasks[slot["task"]], layer)
                item = dict(id=slot["id"], number=1, files=files)
                payload = envelope(identity, [(item, None)])
                if transport.decode(payload, revision) != dict(identity, submissions=[item]):
                    raise ValueError("submission changed in transit")
        refs = {p.name: p.read_text() for p in sorted((SKILL / "references").glob("*.md"))}
        public = dict(identity, candidate=suite.FROZEN, packets=packets,
                      skill=(SKILL / "SKILL.md").read_text(), references=refs)
        raw = encode(public) + "\n"
        protocol.packets(raw)
        report["rejected"] = audit(public, report)
        report["assignments"] = list(schedule.values())
        save_report(out / "packets.json", raw)
        report["passed"] = True
    except Exception:
        report["failure"] = traceback.format_exc()
        raise
    finally:
        save_report(out / "preflight.json", encode(report) + "\n")


def grade(suite, exe, out, revision, run):
    batch = transport.load()
    tasks = suite.tasks()
    schedule = protocol.assignments()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = []
        for item in batch["submissions"]:
            task = tasks[schedule[item["id"]]["task"]]
            pending.append((item, pool.submit(score, suite, exe, task, item["files"], monotonic_ns())))
        results = [dict(job.result(), id=item["id"], number=item["number"]) for item, job in pending]
    save_report(out / "scores.json", encode(dict(revision=revision, prepare=batch["prepare"],
                                                run=run, results=results)) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "grade"))
    parser.add_argument("executable", type=Path)
    parser.add_argument("out", type=new_report)
    args = parser.parse_args()
    revision = os.environ["GITHUB_SHA"]
    run = int(os.environ["GITHUB_RUN_ID"])
    if (subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != revision
            or os.environ["GITHUB_EVENT_NAME"] != "workflow_dispatch"):
        raise ValueError("requires a dispatch on the exact checkout")
    # The independent author supplies this module only after candidate freeze.
    from .. import suite

    args.out.mkdir()
    command = prepare if args.action == "prepare" else grade
    command(suite, args.executable.resolve(strict=True), args.out, revision, run)


if __name__ == "__main__":
    main()
