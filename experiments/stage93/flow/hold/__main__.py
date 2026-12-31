"""Run the independent tape punch vectors, consumer faults and restoration."""
import argparse
from collections import deque
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from . import circuit, oracle

LIBRARY = Path(__file__).resolve().parents[1] / "lib"


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def ledger(stage, rows, samples):
    """Count the observed handshakes and match the physical columns in order."""
    pending = deque()
    accepted = punched = stalled = idle = bypassed = 0
    full_exchange = full_reject = other_exchange = 0
    canceled = []
    sweep = set()
    held_input = None
    first_punch = None
    capacity = oracle.BUFFERS[stage].capacity
    for i, (row, sample) in enumerate(zip(rows, samples, strict=True), 1):
        check(sample == dict(sample=i, before=row.get("before"), after=row["expect"]),
              (stage, i, sample, row))
        src, pre, post = row["inputs"], sample["before"], sample["after"]
        job = (src["ticket"], src["pattern"]) if src["offer"] else None
        if held_input:
            check(job == held_input, (stage, i, "source changed during stall"))
        if src["rst"]:
            canceled.extend(ticket for ticket, _ in pending)
            pending.clear()
            sweep.clear()
            held_input = None
            check(not post["advance"] and not post["position"], (stage, i, "reset"))
            continue

        entering = job is not None and pre["ready"]
        held_input = job if not entering else None
        leaving = pre["waiting"] and src["permit"] and not src["jam"]
        check(post["advance"] == leaving, (stage, i, "physical advance"))
        if not pre["waiting"]:
            idle += 1
            check(not pre["head_word"], (stage, i, "idle data"))
        elif not leaving:
            stalled += 1
            check(post["waiting"] and pre["head_word"] == post["head_word"],
                  (stage, i, "output changed during stall"))
        if leaving and job:
            if len(pending) == capacity:
                full_exchange += entering
                full_reject += not entering
            elif pending:
                other_exchange += entering
            else:
                bypassed += 1
        if entering:
            pending.append(job)
            accepted += 1
        if leaving:
            ticket, pattern = pending.popleft()
            check(pre["head_word"] == ticket * 128 + pattern, (stage, i, "head"))
            check((post["last_ticket"], post["punches"]) == (ticket, oracle.perforate(pattern)),
                  (stage, i, "punched column"))
            first_punch = first_punch or i
            punched += 1
            sweep.add(pattern)
        check(len(pending) <= capacity, (stage, i, "capacity"))
    check(not pending and not held_input and accepted == punched + len(canceled), stage)
    check(len(sweep) == 128 and len(canceled) == capacity and stalled and idle, stage)
    check(full_exchange + full_reject > 0, (stage, "no full replacement attempt"))
    return dict(samples=len(samples), first_punch=first_punch, accepted=accepted,
                punched=punched, canceled_tickets=canceled, output_stalls=stalled,
                idle=idle, bypassed=bypassed, full_exchange=full_exchange,
                full_reject=full_reject, other_exchange=other_exchange, patterns=len(sweep))


def simulate(compiler, work, stage):
    rows = oracle.workload(stage)
    vectors = work / "vectors.jsonl"
    vectors.write_text("".join(json.dumps(row) + "\n" for row in rows))
    top = work / "tape_punch.xum"
    clean = circuit.source(stage)

    def run(source):
        top.write_text(source)
        return subprocess.run([compiler, top, "--library-root", LIBRARY, "--sim", vectors],
                              capture_output=True, text=True, timeout=30)

    good = run(clean)
    check(good.returncode == 0, good.stderr)
    notices = good.stderr.splitlines()
    if stage in ("fifo", "sync_fifo"):
        expected = f'N_UNVERIFIED_PARAMS: std.queues.{stage} {{"D": 5, "W": 17}} at tape_punch.feed'
        check(len(notices) == 1 and expected in notices[0], notices)
    else:
        check(not notices, notices)
    samples = [json.loads(line) for line in good.stdout.splitlines()]
    check(samples.pop() == dict(status="ok", engine="interpreter", samples=len(rows),
                                checked=len(rows)), stage)
    stats = ledger(stage, rows, samples)
    failures = {}
    for fault, (original, _) in circuit.FAULTS.items():
        diff = oracle.first_difference(stage, rows, fault)
        broken = run(circuit.inject(clean, fault))
        check(broken.returncode == 1 and len(broken.stdout.splitlines()) == diff["sample"] - 1,
              (stage, fault, broken.stderr))
        message = ("E_MISMATCH: sample {sample} phase={phase} signal={signal} "
                   "expected={expected} actual={actual}").format(**diff)
        check(message + " inputs=" in broken.stderr, (stage, fault, message, broken.stderr))
        location = re.search(r"tape_punch\.xum:(\d+):(\d+): E_MISMATCH: .*\(end column (\d+)\)",
                             broken.stderr)
        check(location, broken.stderr)
        line, start, end = map(int, location.groups())
        check(f"drive {diff['signal']} =" in top.read_text().splitlines()[line - 1], broken.stderr)
        injection = clean[:clean.index(original)].count("\n") + 1
        failures[fault] = dict(**diff, changed_line=injection, diagnostic=f"{line}:{start}-{end}")
    restored = run(clean)
    check(restored.returncode == 0 and restored.stdout == good.stdout and restored.stderr == good.stderr,
          (stage, "restoration", restored.stderr))
    return dict(**stats, notices=len(notices), faults=failures, restored=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = {stage: simulate(args.compiler, Path(tmp), stage) for stage in oracle.BUFFERS}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
