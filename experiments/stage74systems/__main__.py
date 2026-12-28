"""Independently verify the system workload, including the pre-edge samples."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest
from . import LENGTHS, _archive, build

# First contested offer, accepted array input, watchdog assertion, unforwarded read.
FAULTS = dict(r6c=(122, "grant_dma"), n4b=(342, "a_word"), r8=(258, "wd_reset"), ram=(843, "q"))


def command(compiler, project):
    args = [compiler, project["top"]]
    for path in project["libs"]:
        args.extend(["--lib", path])
    for key, path in project["images"].items():
        args.extend(["--image", key + "=" + path])
    return args + ["--events" if project["events"] else "--sim", "rows.jsonl", "--batch-size", "64"]


def validate(stream, rows, events, *, fault=False):
    unit = "event" if events else "sample"
    for i, row in enumerate(rows, 1):
        actual = json.loads(stream.readline())
        expected = {unit: i, "after": row["expect"]}
        if not events:
            expected["before"] = row.get("before")
        if actual != expected or any(type(v) is not int for phase in ("after", "before")
                                      for v in (actual.get(phase) or {}).values()):
            raise ValueError(f"{unit} {i}: incomplete or wrong observation")
    summary = dict(engine="interpreter", status="ok", checked=len(rows), **{unit+"s": len(rows)})
    if not fault and json.loads(stream.readline()) != summary:
        raise ValueError("wrong summary")
    if stream.readline():
        raise ValueError("trailing output")


def check(compiler, name, project):
    work = Path(project["top"]).parent
    args = command(compiler, project)
    events = project["events"]
    rows = project["rows"]
    vectors = work / "rows.jsonl"
    replies = work / "out.jsonl"

    def execute(data):
        with vectors.open("w") as stream:
            for row in data:
                print(json.dumps(row, separators=(",", ":")), file=stream)
        with replies.open("wb") as output:
            return subprocess.run(args, cwd=work, stdout=output, stderr=subprocess.PIPE,
                                  text=True, timeout=180)

    proc = execute(rows)
    if proc.returncode or proc.stderr:
        raise ValueError(f"{name}: unexpectedly rejected input {proc.stderr[:600]}")
    with replies.open("rb") as stream:
        validate(stream, rows, events)
    result = dict(rows=len(rows), signals=len(rows[0]["expect"]), events=events,
                  before=sum("before" in row for row in rows), vectors=digest(vectors),
                  observations=digest(replies))

    if len(rows) == LENGTHS[name] and name in ("r6c", "n4b"):
        profile = "pipe/race" if name == "r6c" else "irq"
        if result["vectors"] != _archive(name)["projects"][profile]["vectors_sha256"]:
            raise ValueError(f"{name}: full trace changed since system verification")

    n, signal = FAULTS[name]
    changed = rows[n-1]["expect"].copy()
    value = changed[signal]
    changed[signal] ^= 1
    proc = execute([*rows[:n-1], dict(rows[n-1], expect=changed), rows[n]])
    at = f"event {n}" if events else f"sample {n} phase=after"
    marker = f"E_MISMATCH: {at} signal={signal} expected={value ^ 1} actual={value}"
    if proc.returncode != 1 or marker not in proc.stderr:
        raise ValueError(f"{name}: expected {marker}, got {proc.stderr[:600]}")
    with replies.open("rb") as stream:
        validate(stream, rows[:n-1], events, fault=True)
    return dict(**result, injected=marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--full", action="store_true")
    options = parser.parse_args()
    compiler = options.compiler.resolve(strict=True)
    identifier = digest(compiler)
    with TemporaryDirectory() as work:
        projects = build(Path(work), compiler, full=options.full, before=True)
        results = {name: check(compiler, name, project) for name, project in projects.items()}
    if identifier != digest(compiler):
        raise ValueError("compiler changed during verification")
    print(json.dumps(dict(compiler=identifier, full=options.full, cases=results),
                     indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
