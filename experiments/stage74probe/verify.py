"""Verify timing fields and compare complete probe traces to the public CLI."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.cases import SUITES, prepare, workloads
from ..stage74systems import build
from . import digest

KEYS = {k + "_ns" for k in ("read", "build", "parse", "specialize", "graph", "plan",
                            "decode", "init", "kernel", "check", "encode", "write")}


def timings(raw):
    row = json.loads(raw)
    if len(raw.splitlines()) != 1 or row.keys() != KEYS or any(type(v) is not int or v <= 0
                                                               for v in row.values()):
        raise ValueError(f"incomplete probe report {raw!r}")
    if row["parse_ns"] + row["specialize_ns"] + row["graph_ns"] > row["build_ns"]:
        raise ValueError("overlapping build phases")
    return row


def inputs(work, compiler):
    for suite in SUITES:
        for case in workloads(suite):
            prepare(case, work)
            data = json.loads((work / "case.json").read_bytes())
            paths = data["sources"]
            project = dict(top=paths[0], libs=paths[1:], params=data["params"], images={}, events=False)
            yield case.name, project, case.args(compiler)
    for name, case in build(work, compiler, before=True).items():
        with (work / "checked.jsonl").open("w") as stream:
            for row in case.pop("rows"):
                print(json.dumps(row, separators=(",", ":")), file=stream)
        args = [compiler, case["top"]]
        for path in case["libs"]:
            args.extend(["--lib", path])
        for key, path in case["images"].items():
            args.extend(["--image", f"{key}={path}"])
        yield name, case, args


def verify(work, compiler, probe):
    results = {}
    command = [probe, "case.json", "checked.jsonl"]
    for name, case, args in inputs(work, compiler):
        (work / "case.json").write_text(json.dumps(case))
        mode = "--events" if case["events"] else "--sim"
        cli = subprocess.run([*args, mode, "checked.jsonl", "--batch-size", "64"],
                             cwd=work, check=True, capture_output=True, timeout=90)
        p = subprocess.run(command, cwd=work, capture_output=True, timeout=90)
        if cli.stderr or p.returncode or not p.stdout or p.stdout != cli.stdout:
            raise ValueError(f"{name}: replay differs {p.stderr[:320]}")
        timings(p.stderr)
        results[name] = dict(sha256=sha256(p.stdout).hexdigest(), rows=p.stdout.count(b"\n") - 1)
        file = work / "checked.jsonl"
        with file.open() as stream:
            first = json.loads(stream.readline())
            second = json.loads(stream.readline())
        wrong = first["expect"].copy()
        wrong[next(iter(wrong))] ^= 1
        mutations = [[dict(first, expect=wrong)]]
        if "before" in second:
            second.pop("before")
            mutations.append([first, second])
        for rows in mutations:
            file.write_text("".join(json.dumps(r) + "\n" for r in rows))
            p = subprocess.run(command, cwd=work, capture_output=True, timeout=90)
            if p.returncode != 1 or p.stdout or b"expected=" not in p.stderr:
                raise ValueError(f"{name}: did not reject wrong expectation or missing phase")
        results[name]["rejected"] = len(mutations)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--probe", type=Path, required=True)
    args = parser.parse_args()
    compiler, probe = args.compiler.resolve(), args.probe.resolve()
    ids = dict(compiler=digest(compiler), probe=digest(probe))
    with TemporaryDirectory() as tmp:
        cases = verify(Path(tmp), compiler, probe)
    if ids != dict(compiler=digest(compiler), probe=digest(probe)):
        raise ValueError("binary changed during verification")
    print(json.dumps(dict(**ids, cases=cases), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
