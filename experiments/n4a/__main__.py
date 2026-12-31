"""Replay the complete polling system, optionally retaining an exportable build."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import faults, layout, run


def measure(work, compiler, quick, orc):
    ports, args, report = run.execute(work, compiler)
    report.update(layout=layout.report(), manifest=json.loads((work/"project.json").read_bytes()),
                  vectors_sha256=sha256((work/"vectors.jsonl").read_bytes()).hexdigest(),
                  compiler_sha256=sha256(compiler.read_bytes()).hexdigest())
    if not quick:
        report["faults"] = faults.run(work, compiler, ports.vectors, report["jobs"])
    report["orc"] = "not_run"
    if orc:
        probe = subprocess.run([orc.resolve(), *args, "--sim", "vectors.jsonl",
                                "--engine", "orc"], capture_output=True, cwd=work, timeout=20)
        if (probe.returncode != 1 or probe.stdout or b"E_TARGET" not in probe.stderr
                or b"does not support memory cells" not in probe.stderr.lower()):
            raise ValueError(f"unexpected ORC result {probe.returncode} {probe.stderr!r}")
        report["orc"] = "E_TARGET"
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    p.add_argument("--quick", action="store_true", help="skip compiler fault injections")
    p.add_argument("--orc", type=Path)
    p.add_argument("--export", type=Path)
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    with TemporaryDirectory() as directory:
        report = measure(args.export or Path(directory), args.compiler, args.quick, args.orc)
    result = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.json:
        args.json.write_text(result)
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
