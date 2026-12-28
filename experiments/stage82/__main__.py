"""Exercise the actual unpacked binary with unchanged reference inputs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from ..stage74 import digest
from ..stage74.report import require
from . import compare, read


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "out"):
        cli.add_argument("--"+key, required=True, type=Path)
    args = cli.parse_args()
    exe, jit = args.compiler.resolve(strict=True), args.orc.resolve(strict=True)
    stamps = [digest(exe), digest(jit)]
    work = args.out.resolve()
    work.mkdir(parents=True)

    def run(name, module, *flags, stdout=False):
        dest = work/name
        cmd = [sys.executable, "-m", "experiments."+module, "--compiler", exe, *flags]
        if not stdout:
            cmd.extend(["--out", dest])
        log = work/(name+(".json" if stdout else ".log"))
        with log.open("xb") as buf:
            subprocess.run(cmd, stdout=buf, check=True, timeout=600)
        require([digest(exe), digest(jit)] == stamps, "program changed")
        return read(log if stdout else dest/"results.json")

    reports = dict(project=run("project", "stage81project", "--compare"),
                   editor=run("editor", "stage81editor", stdout=True))
    for name in ("initial", "modified"):
        reports[name] = run(name, "stage82capture.check", name, "--compare")
    reports["patch"] = run("patch", "stage82patch.check", "--orc", jit, "--faults", "--compare")
    reports["systems"] = run("systems", "stage74systems", "--full", stdout=True)
    summary = compare(reports, *stamps)
    (work/"summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
    print("matched", len(reports), "reports", *stamps)


if __name__ == "__main__":
    main()
