"""Independent transfer ledger for this clock calendar; no Gray encoding."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).parent


def sequences():
    plan = json.loads((HERE / "plan.json").read_text())
    rows = [event["inputs"] for event in plan["events"]]
    choices = [(i, key, domain) for i, row in enumerate(rows)
               for key, domain in row.items() if isinstance(domain, list)]
    if [(i + 1, key) for i, key, _ in choices] != [(10, "d"), (12, "d"), (17, "take")]:
        raise ValueError("unexpected input space")
    for values in product(*(domain for _, _, domain in choices)):
        inputs = [row.copy() for row in rows]
        for (i, key, _), value in zip(choices, values):
            inputs[i][key] = value
        yield inputs


def expected(inputs, lose):
    # On this schedule four common edges release the two domains.
    # The reader then stops for two source edges. Two reader-only
    # edges expose both entries before the first dequeue opportunity.
    first_read = 17 if inputs[16]["take"] or lose else 19
    second_read = first_read + 2
    # A simultaneous write edge cannot see the new read progress.
    # Two subsequent source edges are required before space returns.
    free = first_read + 4
    for step in range(1, 27):
        head = 10 if step < first_read else 12
        available = 15 <= step < second_read
        yield dict(ready=int(8 <= step < 12 or free <= step < 26),
                   valid=int(available), dout=inputs[head - 1]["d"] if available else 0)


def replay(compiler, engine):
    differences = Counter()
    for inputs in sequences():
        legal = list(expected(inputs, False))
        faulty = list(expected(inputs, True))
        first = next((i for i, (a, b) in enumerate(zip(legal, faulty), 1) if a != b), 0)
        differences[first] += 1
        for name, outputs in (("good", legal), ("equivalent", legal), ("bad", faulty)):
            data = "".join(json.dumps(dict(inputs=p, expect=q)) + "\n"
                           for p, q in zip(inputs, outputs, strict=True))
            proc = subprocess.run([compiler, HERE / (name + ".xdl"), "--engine", engine,
                                   "--events", "-"], input=data, capture_output=True,
                                  text=True, check=True, timeout=20)
            *rows, summary = map(json.loads, proc.stdout.splitlines())
            want = dict(checked=26, events=26, engine=engine, status="ok")
            if summary != want or [r["after"] for r in rows] != outputs:
                raise ValueError((name, summary, inputs))
    if differences != {0: 16, 17: 12, 19: 4}:
        raise ValueError(differences)
    print(engine, "matched / first mismatch at 17 / at 19:",
          differences[0], differences[17], differences[19])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--engine", choices=("interpreter", "orc"), default="interpreter")
    args = parser.parse_args()
    replay(args.compiler.resolve(strict=True), args.engine)
