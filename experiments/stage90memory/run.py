"""Replay just the active part of the 90c persistent workload, without measuring time."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from xumi_tools.coverage import require
from ..editor import test_server
from ..stage90resident import STEPS, diagnostic_digest
from ..stage90resident.run import Client
from ..stage90reuse import PROGRAM, WORKSPACE, digest, tree
from . import BLOCK, HERE, ROUNDS


def pages(pid):
    values = {line.split(":")[0]: int(line.split()[1]) for line in
              Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()[1:]}
    return dict(pid=pid, private=values["Private_Dirty"] + values["Private_Clean"],
                rss=values["Rss"], pss=values["Pss"], swap=values["Swap"])


def run(compiler, mode, rounds):
    cpu, = os.sched_getaffinity(0)
    require(cpu in (4, 5) and digest(compiler) == PROGRAM, "CPU or compiler")
    samples = []
    executions = sha256()
    with ExitStack() as stack:
        log = Path(stack.enter_context(TemporaryDirectory())) / "log.jsonl"
        if mode != "plain":
            argv = [sys.executable, "-m", "experiments.stage90memory.probe", mode, str(log)]
            stack.enter_context(patch.object(test_server, "EDITOR", argv))
        # Skip the 90c wake and intentional child death. All original active edits
        # still go through the real stdio client, checks and fresh V1 executions.
        c = Client(stack, compiler, "persistent", rounds, lambda: 0)
        c.changes = islice(c.changes, rounds * len(STEPS))
        for i in range(rounds + 1):
            if i:
                for step in STEPS:
                    result = c.edit(step)[-1]
                    if result:
                        executions.update(result.encode())
            if i % BLOCK == 0:
                samples.append(dict(round=i, server=pages(c.pid), compiler=pages(c.child)))
        run = c.finish()
        require(run["events"] == [["+", c.child]] + [["", c.child]] * (2 + rounds * 3)
                and run["shutdown"] == "-" and run["diagnostics"] == diagnostic_digest(rounds-1, {}),
                "process lifetime or diagnostic mismatch")
        log_rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return dict(mode=mode, cpu=cpu, rounds=rounds, program=digest(compiler),
                python=platform.python_version(), system=platform.platform(), sources={
                    p: tree(Path(p), "*.py") for p in ("xumi_tools/editor", "xumi_tools/project",
                    "experiments/stage90resident", "experiments/stage90reuse")},
                workspace=tree(WORKSPACE), diagnostics=run["diagnostics"],
                executions=executions.hexdigest(), samples=samples, log=log_rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=ROUNDS)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{args.mode}.json"
    require(not path.exists(), "choose a new output directory")
    report = run(args.compiler.resolve(strict=True), args.mode, BLOCK if args.quick else ROUNDS[args.mode])
    with path.open("x") as f:
        json.dump(report, f, sort_keys=True, indent=2)
        f.write("\n")
    print(path)
