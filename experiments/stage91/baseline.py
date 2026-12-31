"""Replay the original common corpus against both released-language executables."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.example_history import ROOT as ORIGINAL
from experiments.syntax.suite import cases, VARIANTS
from .types.check import ROOT, equal, identity, run

ARCHIVE = Path(__file__).with_suffix(".json")


def stimulus(vectors):
    for i, (inputs, after, *before) in enumerate(vectors):
        row = dict(inputs=inputs, expect=after)
        if i and before:
            row["before"], = before
        yield row


def exercise(compiler):
    syntax, replay = {}, []
    with TemporaryDirectory() as temp:
        trace = Path(temp) / "vectors.jsonl"
        for name, params, vectors in cases():
            design = Path("examples") / name
            if not params:
                syntax[name] = {}
                for variant in VARIANTS:
                    path = design / f"{variant}.xdl"
                    job = subprocess.run([compiler, path, "--emit", "ir"], cwd=ORIGINAL,
                                         capture_output=True, text=True, timeout=20)
                    row = dict(source=sha256((ORIGINAL / path).read_bytes()).hexdigest())
                    if variant == "next":
                        equal(job.returncode, 0, (path, job.stderr))
                        row["ir"] = sha256(job.stdout.encode()).hexdigest()
                    else:
                        err = re.search(r":(\d+:\d+: E_(?:SYNTAX|CONST)): ", job.stderr)
                        if not job.returncode or not err:
                            raise ValueError((path, job.returncode, job.stderr))
                        row["rejection"] = err.group(1)
                    syntax[name][variant] = row
            rows = list(stimulus(vectors))
            text = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
            trace.write_text(text)
            args = [a for k, v in params.items() for a in ("-P", f"{k}={v}")]
            log = run(ORIGINAL, compiler, design / "next.xdl", *args, "--sim", trace)
            *samples, result = [json.loads(line) for line in log.splitlines()]
            equal(result, dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok"), name)
            equal(len(samples), len(rows), name)
            for i, (observed, expected) in enumerate(zip(samples, rows), 1):
                equal(observed["sample"], i, name)
                equal(observed["after"], expected["expect"], (name, i, "after"))
                if "before" in expected:
                    equal(observed["before"], expected["before"], (name, i, "before"))
            replay.append(dict(circuit=name, params=params, after=len(rows),
                               before=sum("before" in r for r in rows),
                               stimulus=sha256(text.encode()).hexdigest()))
    return dict(syntax=syntax, replay=replay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--published", type=Path,
                        default=ROOT / "target/v101/revised/published-download/kit/xdl")
    parser.add_argument("--default", type=Path, default=ROOT / "target/v101/revised/matrix/default/release/xdl")
    parser.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    release = json.loads((ROOT / "experiments/patch_release/build.json").read_text())
    first, second = args.published.resolve(), args.default.resolve()
    builds = [identity(first, release["package"]["compiler"]),
              identity(second, release["python"]["default"]["compiler"])]
    data = exercise(first)
    equal(data, exercise(second), "two builds")
    data["builds"] = builds
    if args.write:
        save_report(args.write, json.dumps(data, indent=2, sort_keys=True) + "\n")
    else:
        equal(data, json.loads(ARCHIVE.read_text()), "archive")
    print("PASS:", len(data["syntax"]), "triples,", len(data["replay"]), "configurations,",
          sum(r["after"] for r in data["replay"]), "samples per executable")


if __name__ == "__main__":
    main()
