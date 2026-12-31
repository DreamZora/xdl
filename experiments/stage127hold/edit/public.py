"""Public examples for the thermal relay monitor."""
import json
from pathlib import Path
import runpy
import subprocess
import sys


def vector_text(inputs):
    return "".join(json.dumps(dict(inputs=row)) + "\n" for row in inputs)


def verify(xumi, source, inputs, mode="--sim"):
    result = subprocess.run([xumi, source, "--verify", mode, "-"], input=vector_text(inputs),
                            capture_output=True, text=True, timeout=15)
    if not result.stdout:
        raise ValueError(result.stderr)
    return json.loads(result.stdout)


def simulate(xumi, source, inputs):
    result = subprocess.run([xumi, source, "--sim", "-"], input=vector_text(inputs),
                            capture_output=True, text=True, check=True, timeout=15)
    *samples, summary = map(json.loads, result.stdout.splitlines())
    if summary["samples"] != len(inputs) or summary["status"] != "ok":
        raise ValueError(summary)
    return samples


def grade(xumi, answer, inputs):
    if answer.suffix == ".py":
        rows = simulate(xumi, Path(__file__).with_name("thermal.xum"), inputs)
        check = runpy.run_path(str(answer))["check"]
        return check([(v, r["before"]) for v, r in zip(inputs, rows, strict=True)])
    rule, = verify(xumi, answer, inputs)["rules"]
    return rule["triggered"], rule["first"]["row"] if rule["status"] == "failed" else None


if __name__ == "__main__":
    xumi, filename = sys.argv[1:]
    for close in (True, False):
        rows = [dict(rst=int(i == 1), enabled=int(i != 5), service=0,
                     temperature=41 if i in (3, 4) else 40, armed=1,
                     breaker=int(i == 4 and close)) for i in range(1, 9)]
        observed = grade(xumi, Path(filename), rows)
        wanted = (1, None if close else 6)
        print(f"close={close}: expected {wanted}, got {observed}")
        if observed != wanted:
            sys.exit(1)
