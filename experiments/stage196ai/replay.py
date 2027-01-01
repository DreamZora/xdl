"""Replay the archived edits on today's two unpacked programs, without rescoring agents."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from importlib.util import module_from_spec, spec_from_loader
from io import BytesIO
import json
import lzma
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
from time import monotonic_ns

from ..evidence import read_bytes, read_json, snapshot
from ..evidence_output import new_report, save_report

GRADER = "faa4f374e7253198114760d690d5607797a60b77c2dd2ed96738656b299cb11f"
ARCHIVE = "e0751398cd6ab78507774e72aa69ba9e415229fd2b24742fb195b777d4461842"
PREPARE = 53183580064
FOLDER = Path("experiments/stage196ai/evidence") / str(PREPARE)
SOURCES = (
    "experiments/stage196ai", "experiments/stage184/description",
    "experiments/stage185/hardware/fanout", "experiments/stage133bind/sandbox.py",
    "experiments/evidence_output.py", "experiments/stage183ai/host.py",
    "experiments/stage183ai/report.py", "experiments/stage183ai/transport.py",
)


def records(root, host, packets, prepare, summary):
    """Restore only the host journal layout so the original receipt checks can run."""
    jobs = packets["packets"]
    identity = dict(revision=GRADER, prepare=PREPARE)
    raw = lzma.decompress(read_bytes(ARCHIVE, FOLDER / "records.tar.xz"))
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as tar:
        members = [member.name for member in tar if not member.isdir()]
        expected = {"runs.jsonl", "attempts.jsonl"} | {
            f"{job['id']}/1/{name}" for job in jobs for name in job["start"]
        }
        if len(members) != len(expected) or set(members) != expected:
            raise ValueError("unexpected or repeated draft files")

        def rows(name):
            for line in tar.extractfile(name):
                yield json.loads(line, object_pairs_hook=host.transport.unique)

        runs = set(summary["runs"])
        if len(runs) != 55 or len(summary["runs"]) != 55:
            raise ValueError("wrong grading batch count")
        for batch in rows("runs.jsonl"):
            run = batch["metadata"]["run"]
            runs.remove(run)
            path = root / "runs" / str(run)
            path.mkdir(parents=True)
            save_report(path / "metadata.json", json.dumps(batch["metadata"]))
            save_report(path / "scores.json", json.dumps(batch["grade"]))
        if runs:
            raise ValueError(f"missing batches: {runs}")
        batches, receipts = host.grades(root, identity, prepare)
        copies = {}
        for row, job in zip(rows("attempts.jsonl"), jobs, strict=True):
            key = job["id"]
            if any(row[k] != job[k] for k in host.JOB):
                raise ValueError(f"wrong assignment: {key}")
            folder = root / "records" / key
            files = {name: tar.extractfile(f"{key}/1/{name}").read().decode()
                     for name in job["start"]}
            host.transport.write_files(folder / "1", files)
            save_report(folder / "events.json", json.dumps(row))
            host.session(root, job, identity, batches, receipts, copies)
            event = row["events"][-1]
            if (event["action"] != "submit" or event["number"] != 1
                    or not event["result"]["public"]["ok"] or not event["result"]["independent"]["ok"]):
                raise ValueError(f"expected the original verified first draft: {key}")
            yield key, job["task"], files, event["result"]
        if receipts or len(copies) != 72:
            raise ValueError("unmatched submissions or scores")


def controls(suite, runner, preflight):
    tasks = suite.tasks()
    if (not preflight["passed"] or preflight["prepare"] != PREPARE or preflight["revision"] != GRADER
            or preflight["freeze"]["candidate"] != suite.FROZEN or tasks.keys() != preflight["tasks"].keys()):
        raise ValueError("wrong preflight or task inventory")
    for name, task in tasks.items():
        original = preflight["tasks"][name]
        if original["fault"] != task.fault:
            raise ValueError(f"wrong designated fault: {name}")
        runner.validate(task, original)
        for layer in runner.LAYERS:
            yield f"{name}/{layer}", name, getattr(task, layer), original[layer]


def observation(case):
    # The original grader checks the actual diagnostic when a command must
    # reject. Retain its outcome, not temporary paths or full compiler prose.
    result = {key: case[key] for key in ("scope", "syntax", "compiled", "ok", "failures")}
    result["exits"] = [t["exit"] for t in case["tools"]]
    if "deliveries" in case:
        result["deliveries"] = case["deliveries"]
    if "runs" in case:
        result["runs"] = [{k: v for k, v in run.items() if k not in ("diagnostic", "reason")}
                          for run in case["runs"]]
    return result


def first_difference(path, before, after):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                return f"{path}.{key} present only in {'archive' if key in before else 'replay'}"
            if before[key] != after[key]:
                return first_difference(f"{path}.{key}", before[key], after[key])
    if isinstance(before, list) and isinstance(after, list):
        for i, (a, b) in enumerate(zip(before, after)):
            if a != b:
                return first_difference(f"{path}[{i}]", a, b)
        return f"{path}: expected {len(before)} entries, got {len(after)}"
    return f"{path}: expected {str(before)[:320]}, got {str(after)[:320]}"


def verify(suite, runner, exe, task, files, expected):
    grade = runner.score(suite, exe, task, files, monotonic_ns())
    # Convert the reader's tuples to the same representation as its archived JSON.
    actual = json.loads(json.dumps(grade))
    if actual["changed"] != expected["changed"]:
        raise ValueError("changed file set differs")
    checks = {}
    for label, case, original in zip(("public", "hidden1", "hidden2"),
                                     [actual["public"], *actual["independent"]["cases"]],
                                     [expected["public"], *expected["independent"]["cases"]], strict=True):
        before, after = observation(original), observation(case)
        if before != after:
            reason = first_difference(label, before, after)
            raise ValueError(f"{reason}; {case['error'][:400]}")
        checks[label] = dict(ok=case["ok"], failures=case["failures"], commands=len(case["tools"]))
    return checks


def replay(exe, suite, runner, cases, images):
    result = dict(version=subprocess.check_output([exe, "--version"], text=True).strip(),
                  checks={}, failures={})
    try:
        result["examples"] = suite.examples(exe)["images"]
        if result["examples"] != images:
            raise ValueError("different handoff or profile images")
    except Exception as error:
        result["failures"]["examples"] = repr(error)
    tasks = suite.tasks()
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {key: pool.submit(verify, suite, runner, exe, tasks[name], files, expected)
                for key, name, files, expected in cases}
        for key, job in jobs.items():
            try:
                result["checks"][key] = job.result()
            except Exception as error:
                result["failures"][key] = repr(error)[:1800]
    result["first_failure"] = next(iter(result["failures"]), None)
    print(exe, len(result["checks"]), "matches; first difference:", result["first_failure"], flush=True)
    return result


def run(default, jit):
    revision = os.environ["GITHUB_SHA"]
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != revision:
        raise ValueError("wrong Actions checkout")
    elf = subprocess.check_output(["readelf", "-W", "-l", "-d", jit], text=True)
    if default.samefile(jit) or "INTERP" in elf or "(NEEDED)" in elf:
        raise ValueError("expected distinct ordinary and static ORC kits")
    with snapshot(GRADER, *SOURCES) as root:
        # Relative imports from the frozen suite can resolve only inside this
        # explicit package. In particular, never fall back to the live grader.
        spec = spec_from_loader("_editing196", loader=None, is_package=True)
        spec.submodule_search_locations.append(str(root / "experiments"))
        sys.modules[spec.name] = module_from_spec(spec)
        from _editing196.stage196ai import suite
        from _editing196.stage196ai.host import report, runner

        packets = report.protocol.packets(gzip.decompress(read_bytes(ARCHIVE, FOLDER / "packets.json.gz")))
        preflight = json.loads(lzma.decompress(read_bytes(ARCHIVE, FOLDER / "preflight.json.xz")))
        prepare = read_json(ARCHIVE, FOLDER / "prepare.json")
        summary = read_json(ARCHIVE, FOLDER / "summary.json")
        if (prepare["id"] != PREPARE or prepare["head_sha"] != GRADER or prepare["conclusion"] != "success"
                or any(d["candidate"] != suite.FROZEN or d["revision"] != GRADER or d["prepare"] != PREPARE
                       for d in (packets, summary))):
            raise ValueError("frozen suite and original receipts differ")
        tasks = suite.tasks()
        if any(p["start"] != tasks[p["task"]].start for p in packets["packets"]):
            raise ValueError("starter differs from the task")
        cases = [*controls(suite, runner, preflight), *records(root, report, packets, prepare, summary)]
        builds = {name: replay(exe, suite, runner, cases, preflight["examples"]["images"])
                  for name, exe in (("default", default), ("static-orc", jit))}
        return dict(scope="public_regression", revision=revision, run=int(os.environ["GITHUB_RUN_ID"]),
                    platform=platform.platform(), python=platform.python_version(),
                    original=dict(compiler=suite.FROZEN, grader=GRADER, archive=ARCHIVE, prepare=PREPARE),
                    builds=builds)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("--jit", type=Path, required=True)
    cli.add_argument("--out", type=new_report, required=True)
    args = cli.parse_args()
    data = run(args.xumi.resolve(strict=True), args.jit.resolve(strict=True))
    save_report(args.out, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    if any(build["failures"] for build in data["builds"].values()):
        raise SystemExit("Editing replay differs; see each kit's first_failure and failures")
