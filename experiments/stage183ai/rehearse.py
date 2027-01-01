"""Exercise the real dispatch and collection path without opening any scored session."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

from ..evidence_output import new_report, save_report
from . import host, report, runner


def exercise(folder, layer, task):
    def call(*args):
        return subprocess.check_output([sys.executable, "-B", "trial.py", *args], cwd=folder,
                                       text=True, timeout=2200)

    if "// BEGIN " not in call("open") or "expect" not in call("more", "public.jsonl"):
        raise ValueError("missing prompt or public trace")
    if "module " not in call("explain", "sync"):
        raise ValueError("missing compiler example")
    files = task.mutant if layer == "mutant" else task.solution
    for name, text in files.items():
        (folder / "draft" / name).write_text(text)
    if layer == "outside":
        with (folder / "draft/top.xum").open("a") as changed:
            changed.write("\n")
    return call("submit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packets", type=Path)
    parser.add_argument("destination", type=new_report)
    parser.add_argument("--ref", required=True)
    args = parser.parse_args()
    out = args.destination.resolve()
    out.mkdir(mode=0o700)
    save_report(out / "REHEARSAL", "Scripted transport check only. Never count these as AI sessions.\n")
    root = out / "clients"
    host.create(args.packets, root)
    packet = host.packets(args.packets.read_bytes())
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != packet["revision"]:
        raise ValueError("exercise the exact preflight checkout")
    tasks = runner.tasks()
    roles = ("solution", "mutant", "outside")
    samples = [(root / job["id"], role, tasks[job["task"]]) for job, role in zip(packet["packets"], roles)]
    args_host = [sys.executable, "-u", "-B", "-m", "experiments.stage183ai.host"]
    with subprocess.Popen([*args_host, "serve", root, "--ref", args.ref],
                          stdout=subprocess.PIPE, text=True) as proc:
        if proc.stdout.readline().strip() != "ready 72":
            raise RuntimeError("rehearsal host failed to start")
        try:
            with ThreadPoolExecutor(max_workers=len(samples)) as pool:
                replies = list(pool.map(lambda sample: exercise(*sample), samples))
        finally:
            subprocess.run([*args_host, "finish", root], check=True)
        if proc.wait():
            raise RuntimeError("rehearsal host failed")
    report.report(root, out / "scripted")
    summary = json.loads((out / "scripted/summary.json").read_bytes())
    combined = [sum(arm[k] for arm in summary["by_arm"].values())
                for k in ("opened", "completed", "false_accept", "scope_errors", "tool_failures")]
    if (combined != [3, 1, 1, 1, 0] or len(summary["runs"]) != 1
            or replies[0] != replies[1] or not replies[0].startswith("公开通过")
            or not replies[2].startswith("公开未过")):
        raise ValueError("rehearsal public feedback or archived verdict mismatch")
    print("REHEARSAL ONLY: three distinct verdicts in run", summary["runs"][0])


if __name__ == "__main__":
    main()
