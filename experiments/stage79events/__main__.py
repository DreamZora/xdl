"""Run two windows; a failed screen is retained as diagnostic-only evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import signal
from tempfile import TemporaryDirectory
from threading import Event

from ..stage74 import digest, fault
from ..stage78perf import choose, preflight
from ..stage79a import ORDERS
from ..stage79a.__main__ import policy, watch
from . import archived, edits, events, require, write


def timeout(_signum, _frame):
    raise TimeoutError("event and edit window exceeded 180 seconds")


def identities(tools):
    raw = archived()["tools"]
    result = {}
    for label, key in (("A", "base"), ("B", "test")):
        exe, original, extra = tools[label]
        manifest = json.loads((extra.parents[2]/"timing.json").read_bytes())
        require(digest(exe) == raw[key]["compiler"] and digest(original) == manifest["original"]
                == raw[key]["probe"] and digest(extra) == manifest["measured"], f"changed {label} program")
        result[label] = dict(**raw[key], timing=manifest)
    return result


def window(work, task, tools):
    # Untimed page warm-up and behavioral checks before screening the host.
    for label in "AB":
        events.sample(work, tools[label], task)
    env = preflight()
    choice = choose(env)
    group = choice["best_group"]
    cpu = group[0]
    print("preflight", choice, flush=True)
    row = dict(preflight=env, cpu=cpu, policy=policy(cpu), events=[])
    allowed = os.sched_getaffinity(0)
    done = Event()
    with ThreadPoolExecutor(1) as pool, TemporaryDirectory() as tmp:
        observer = pool.submit(watch, group, allowed, done)
        try:
            os.sched_setaffinity(0, {cpu})
            signal.alarm(180)
            for order in ORDERS:
                values = {k: events.sample(work, tools[k], task) for k in order}
                row["events"].append(dict(order=order, values=values))
            print("finished R8 triplets", len(row["events"]), flush=True)
            row["edits"] = edits.run(Path(tmp), tools)
            signal.alarm(0)
        finally:
            signal.alarm(0)
            done.set()
            os.sched_setaffinity(0, allowed)
            row["samples"] = observer.result()
    row["end_policy"] = policy(cpu)
    edits.verify(row["edits"], cpu)
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("preview", "candidate", "original-a", "original-b", "extra-a", "extra-b", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    tools = {k: [p.resolve(strict=True) for p in v] for k, v in
             (("A", (args.preview, args.original_a, args.extra_a)),
              ("B", (args.candidate, args.original_b, args.extra_b)))}
    tools["R"] = tools["A"]
    programs = identities(tools)
    signal.signal(signal.SIGALRM, timeout)
    args.out.mkdir(parents=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        task = events.prepare(work, tools["A"][0], archived()["cases"]["r8"])
        for i in (1, 2):
            first = [fault(work, [tools[k][0], *task["cli"]], True) for k in "AB"]
            require(first[0] == first[1], "different R8 first error")
            row = window(work, task, tools)
            require(identities(tools) == programs and digest(work/"input") == task["identity"]["checked"],
                    "changed tools or inputs")
            row.update(programs=programs, identity=task["identity"], fault=first[0])
            write(args.out/f"{i}.json.gz", row)
            print("recorded window", i, len(row["edits"]["rows"]), flush=True)


if __name__ == "__main__":
    main()
