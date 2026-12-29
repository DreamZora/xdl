"""Compare the two candidate forms with repeated explicit controls, using one binary."""
from itertools import permutations
import json
import os
from pathlib import Path
from select import select
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits.session import memory_kib, session
from ...stage7d.long_session import encode
from ...stage78lang import require
from ...stage87counter.__main__ import stats
from ...stage102.tensor.project import build, FORMATS
from ...stage102.tensor.reference import JOBS, trace
from .design import ROOTS, TOP, materialize, parameters, source

ORDERS = tuple(permutations(("original", "repeat", "migration")))
ACTIONS = ("first", "repeat", "edit", "restore")


def schedule(work, job, version, delivery):
    text = source(version)
    edit = ("full * span", "span * full") if version == "function" else ("(X - 1) * C", "C * (X - 1)")
    offset = text.rindex("const HC =") if version != "function" else 0
    changed = text[:offset] + text[offset:].replace(*edit)
    require(text != changed, "edit missing from " + version)
    for action in (("first",) if delivery else ACTIONS):
        body = changed if action == "edit" else text
        msg = dict(top=TOP, version=1, params=parameters(job, version), sim="active.jsonl",
                   library_roots=ROOTS, emit=list(FORMATS) if delivery else [],
                   no_source_comments=delivery, overlays={str(work / TOP): body})
        yield action, (encode(msg) + "\n").encode()


def collect(exe, job, version, delivery):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        args = materialize(work, exe, job, "original")
        records = trace(job).rows[:32]
        with (work / "active.jsonl").open("w") as f:
            for pins, after, before in records:
                print(encode(dict(inputs=pins, expect=after, **({"before": before} if before else {}))), file=f)
        expected = [dict(sample=i, before=b, after=a) for i, (_, a, b) in enumerate(records, 1)]
        expected.append(dict(status="ok", samples=32, checked=32, engine="interpreter"))
        artifacts = {k: build(work, args, "--emit", k, "--no-source-comments")
                     for k in (FORMATS if delivery else ())}
        packets = {label: list(schedule(work, job, version if label == "migration" else "original", delivery))
                   for label in ORDERS[0]}
        data = {label: {phase: [] for phase in (("first", "peak_kib") if delivery else (*ACTIONS, "peak_kib"))}
                for label in ORDERS[0]}
        for order in ORDERS * (2 if delivery else 17):
            for label in order:
                start = perf_counter_ns()
                with session(work, exe) as proc:
                    for action, packet in packets[label]:
                        if action == "first":
                            cpu = wait = 0
                        else:
                            cpu, wait = stats(proc.pid)
                            start = perf_counter_ns()
                        proc.stdin.write(packet)
                        proc.stdin.flush()
                        require(select([proc.stdout], [], [], 15)[0], "V1 timeout")
                        raw = proc.stdout.readline()
                        elapsed = perf_counter_ns() - start
                        done, waited = stats(proc.pid)
                        reply = json.loads(raw)
                        require(reply["ok"] and reply["artifacts"] == artifacts and
                                reply["trace"] == expected, (label, action))
                        rebuilt = reply["rebuilt"]
                        require(len(rebuilt) + len(reply["reused"]) == 8 and
                                reply["plan_reused"] == (action == "repeat") and
                                (len(rebuilt) == 8 if action == "first" else
                                 rebuilt == ([] if action == "repeat" else ["engine"])), action)
                        data[label][action].append([elapsed, done - cpu, waited - wait])
                    data[label]["peak_kib"].append(memory_kib(proc)["peak"])
        return data


def main():
    exe = Path(sys.argv[1]).resolve(strict=True)
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) == 1, "pin one CPU with taskset")
    out = dict(cpu=cpus[0], initial_load=os.getloadavg()[0], units=['wall_ns', 'cpu_ns', 'wait_ns'])
    for group in ("editing", "delivery"):
        out[group] = {
            name: {kind: collect(exe, JOBS[name], kind, group == "delivery")
                   for kind in ("derived", "function")}
            for name in ("narrow", "wide")
        }
    out["final_load"] = os.getloadavg()[0]
    print(json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
    main()
