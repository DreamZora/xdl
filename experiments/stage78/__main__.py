"""Replay the four stage 78 hardware and project checks with one development build."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from ..stage78lang.replay import digest, require
from ..stage78mask import CURRENT

ROOT = Path(__file__).resolve().parents[2]
SUITES = {
    "lang": "fixed.json",
    "mask": "results.json",
    "state": "results.json",
    "project": "results.json",
}


def verify(name, result, compiler):
    reference = ROOT / "experiments" / ("stage78" + name) / SUITES[name]
    expected = json.loads(reference.read_bytes())
    identity = expected["identity"] if name == "lang" else expected
    identity["compiler"] = compiler
    require(result == expected, f"{name}: changed observations, inputs or tools")
    return digest(reference)


def run(compiler, baseline, lib, out):
    require(digest(lib/"trial/XMaskMerge.xdl") == digest(CURRENT), "wrong mask implementation")
    original = digest(compiler)
    reports = {}
    out.mkdir(parents=True)
    for name in SUITES:
        folder = out / name
        args = [sys.executable, "-m", "experiments.stage78" + name, "--compiler", compiler]
        if name in ("lang", "mask"):
            args.extend(["--library-root", lib])
        if name == "project":
            args.extend(["--baseline", baseline])
        path = folder / "results.json"
        if name == "mask":
            folder.mkdir()
            with path.open("xb") as stream:
                subprocess.run(args, check=True, cwd=ROOT, stdout=stream)
        else:
            subprocess.run([*args, "--out", folder], check=True, cwd=ROOT)
        reference = verify(name, json.loads(path.read_bytes()), original)
        reports[name] = dict(reference=reference, actual=digest(path))
    require(digest(compiler) == original, "compiler changed")
    return dict(compiler=original, baseline=digest(baseline), reports=reports)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "baseline", "library-root", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    out = args.out.resolve()
    report = run(args.compiler.resolve(strict=True), args.baseline.resolve(strict=True),
                 args.library_root.resolve(strict=True), out)
    (out/"summary.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print("Verified", ", ".join(report["reports"]), report["compiler"])


if __name__ == "__main__":
    main()
