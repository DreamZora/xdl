"""Observe public loader or historical baseline costs separately from the uninstrumented CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys

from experiments.evidence_output import new_report
from experiments.stage197.quality.__main__ import NATIVE
from experiments.stage197.reference import require


def main(program, data, report, candidate=None):
    if candidate:
        from experiments.stage197.load.__main__ import METADATA, SWITCHES
    cpus = sorted(os.sched_getaffinity(0))
    with new_report(report).open("x") as log:
        for window, core in enumerate((cpus[0], cpus[-1]), 1):
            os.sched_setaffinity(0, {core})
            for trial in range(1, 7):
                for key in ("BP" if (window + trial) % 2 else "PB"):
                    part, revision = NATIVE[key]
                    inputs = [data / part / name for name in ("device.json", "switches.bin")]
                    programs = [("baseline", program)]
                    if candidate:
                        programs.append(("candidate", candidate))
                        if (window + trial) % 2:
                            programs.reverse()
                    for arm, executable in programs:
                        observed = subprocess.check_output([executable, data / part], timeout=240, text=True)
                        rows = {v["name"]: v for v in map(json.loads, observed.splitlines())}
                        inventory = dict(
                            name="inventory", revision=revision, wires=1825443,
                            edges=7003384, sites=41320 if key == "B" else 82280)
                        if candidate:
                            inventory.update(metadata=METADATA[key], switches=SWITCHES)
                        require(rows.pop("inventory") == inventory, "wrong package")
                        sample = dict(window=window, core=core, trial=trial, package=key,
                                      bytes=[f.stat().st_size for f in inputs], stages=rows)
                        if candidate:
                            require(set(rows) == {"read", "materialize", "incoming", "release"},
                                    "missing loader stage")
                            sample["arm"] = arm
                        print(json.dumps(sample), file=log, flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
