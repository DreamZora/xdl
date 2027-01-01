"""Replay frozen cases and archived attempts on the independent static ORC kit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import subprocess
from time import monotonic_ns

from ..evidence_output import new_report, save_report
from . import host, report, runner, transport
from .assessment import assess


def attempts(root, suite, revision):
    manifest = host.packets(gzip.decompress(report.read(root / "packets.json.gz")))
    original = manifest["revision"]
    if not subprocess.check_output(["git", "rev-parse", "--verify", f"{original}^{{commit}}"],
                                   text=True).strip() == original:
        raise ValueError("unknown attempt revision")
    # Only evidence and documentation may have been added since preflight.
    subprocess.run(["git", "diff", "--quiet", original, revision, "--", "Cargo.toml", "Cargo.lock",
                    "src", "build.rs", "stdlib", "experiments/stage183ai/*.py",
                    "experiments/stage133bind/sandbox.py"], check=True)
    jobs = runner.assignments(suite)
    for packet in manifest["packets"]:
        slot = jobs[packet["id"]]
        if (any(packet[k] != v for k, v in slot.items())
                or packet["start"] != suite[slot["task"]].start):
            raise ValueError("a different packet set was archived")
    submitted = {}
    for raw in report.read(root / "runs.jsonl").splitlines():
        batch = json.loads(raw, object_pairs_hook=transport.unique)
        marks = batch["grade"]
        metadata = batch["metadata"]
        payload = transport.decode(metadata["payload"], original)
        if (payload["prepare"] != manifest["prepare"] or marks["prepare"] != manifest["prepare"]
                or marks["revision"] != original or marks["run"] != metadata["run"]):
            raise ValueError("archived run does not belong to the preflight")
        pending = {(i["id"], i["number"]): i["files"] for i in payload["submissions"]}
        for item in marks["results"]:
            key = item["id"], item["number"]
            if key in submitted:
                raise ValueError("duplicate archived attempt")
            submitted[key] = pending.pop(key), item
        if pending:
            raise ValueError("missing archived verdicts")
    seen = set()
    for raw in report.read(root / "attempts.jsonl").splitlines():
        row = json.loads(raw, object_pairs_hook=transport.unique)
        if row["id"] in seen or any(row[k] != v for k, v in jobs[row["id"]].items()):
            raise ValueError("inconsistent assignment")
        seen.add(row["id"])
        task = suite[row["task"]]
        for event in row["events"]:
            if event["action"] != "submit" or event["result"] is None:
                continue
            key = row["id"], event["number"]
            files, expected = submitted.pop(key)
            folder = root / key[0] / str(key[1])
            if files != host.read_draft(folder, task.start) or expected != event["result"]:
                raise ValueError("different submitted source or score")
            yield f"{key[0]}/{key[1]}", task, files, expected
    if submitted or seen != jobs.keys():
        raise ValueError("incomplete session archive")


def verdict(row):
    result = [row["scope"], row["changed"]]
    for name in ("public", "independent"):
        stage = row[name]
        result.extend((stage["compiled"], stage["ok"]))
        for case in stage["cases"]:
            result.append({k: case[k] for k in ("elaborated", "native_behavior", "state_bits",
                                                 "wiring", "budget", "samples", "hardware")})
    return result


def run(exe, archive):
    revision = os.environ["GITHUB_SHA"]
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != revision:
        raise ValueError("unexpected Actions checkout")
    elf = subprocess.check_output(["readelf", "-W", "-l", "-d", exe], text=True)
    if "INTERP" in elf or "(NEEDED)" in elf:
        raise ValueError("expected the static ORC kit")
    suite = runner.tasks()
    records = dict(revision=revision, run=int(os.environ["GITHUB_RUN_ID"]), engine="orc",
                   environment=runner.metadata(exe), tasks={}, attempts={})
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = {}
        for name, task in suite.items():
            pending[name] = {layer: pool.submit(assess, exe, task, getattr(task, layer),
                                                 monotonic_ns(), orc=True) for layer in runner.LAYERS}
        for name, layers in pending.items():
            row = records["tasks"][name] = {k: v.result() for k, v in layers.items()}
            runner.validate(suite[name], row)
        if archive is not None:
            jobs = [(key, grade, pool.submit(assess, exe, task, files, monotonic_ns(), orc=True))
                    for key, task, files, grade in attempts(archive, suite, revision)]
            if not jobs:
                raise ValueError("no archived attempts to replay")
            for key, expected, job in jobs:
                actual = records["attempts"][key] = job.result()
                if verdict(expected) != verdict(actual):
                    raise ValueError(f"{key}: archived verdict differs on the static ORC kit")
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("out", type=new_report)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    data = run(args.executable.resolve(strict=True), args.archive)
    save_report(args.out, host.encode(data) + "\n")
    print(f"static ORC: {len(data['tasks'])} reference sets, {len(data['attempts'])} archived attempts")
