"""Byte-for-byte comparison of two Xumi exporters on unchanged project files."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest
from ..project import prepare
from . import TARGETS


def compare(stage, args, baseline, candidate):
    outputs = {}
    for target in TARGETS:
        def emit(compiler):
            return subprocess.run([compiler, *args, "--emit", target], env={"PATH": ""}, cwd=stage,
                                  check=True, stdout=subprocess.PIPE, timeout=300).stdout

        old, new = emit(baseline), emit(candidate)
        if old != new:
            index = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
            raise ValueError(f"{stage.name} {target}: first difference at byte {index}")
        outputs[target] = dict(bytes=len(new), sha256=sha256(new).hexdigest())
    return dict(project_sha256=digest(stage/"project.json"), outputs=outputs)


def main(profiles, generate):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    options = parser.parse_args()
    old, new = options.baseline.resolve(), options.compiler.resolve()
    report = dict(baseline_sha256=digest(old), candidate_sha256=digest(new), profiles={})
    if report["baseline_sha256"] == report["candidate_sha256"]:
        parser.error("expected distinct Xumi binaries")
    with TemporaryDirectory() as directory:
        for tag in profiles:
            stage = Path(directory)/tag
            args = generate(stage, tag)
            report["profiles"][tag] = compare(stage, args, old, new)
    if (digest(old), digest(new)) != (report["baseline_sha256"], report["candidate_sha256"]):
        raise ValueError("compiler changed during comparison")
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if options.json:
        options.json.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main(["poll"], lambda stage, _: prepare(stage)[1])
