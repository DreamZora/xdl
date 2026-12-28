"""Independently export both programs, run both verifiers and compare every byte."""
import argparse
import json
from pathlib import Path
import subprocess

from ..stage7d.measure import digest
from ..stage74.report import require
from ..stage74systems import _materialize
from . import FORMATS, OUTPUTS, PROGRAMS, SYSTEMS


def export(work, program, name):
    work.mkdir()
    args, _ = _materialize(name, work)

    def invoke(*options):
        res = subprocess.run([program, *args, *options], cwd=work, env={"PATH": ""},
                             capture_output=True, timeout=180, check=True)
        require(not res.stderr, res.stderr[:500])
        return res.stdout

    for fmt in OUTPUTS:
        require(not invoke("--emit", fmt, "-o", fmt), fmt)
    receipts = {}
    for key, targets in (("map", ["sv", "v"]), ("netmap", FORMATS)):
        opts = [arg for fmt in targets for arg in ("--verify-" + fmt, fmt)]
        reply = json.loads(invoke("--verify-map", key, *opts))
        require(reply == dict(ok=True, top=SYSTEMS[name], verified=["map", *targets]), key)
        receipts[key] = reply
    return dict(receipts=receipts, files={k: digest(work / k) for k in OUTPUTS})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in PROGRAMS:
        parser.add_argument(role, type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    executables = {role: getattr(args, role).resolve(strict=True) for role in PROGRAMS}
    require({r: digest(p) for r, p in executables.items()} == PROGRAMS, "wrong program")
    args.folder.mkdir()
    result = dict(programs=PROGRAMS, cases={})
    for name in SYSTEMS:
        root = args.folder / name
        root.mkdir()
        records = {r: export(root / r, p, name) for r, p in executables.items()}
        require(records["rc2"] == records["trial"], name)
        original, trial = root / "rc2", root / "trial"
        names = {p.name for p in original.iterdir()}
        require(names == {p.name for p in trial.iterdir()}, "different project files")
        for k in names:
            require((original / k).read_bytes() == (trial / k).read_bytes(), f"{name}/{k}")
        result["cases"][name] = records
        print(name, "identical", flush=True)
    require({r: digest(p) for r, p in executables.items()} == PROGRAMS, "program changed")
    (args.folder / "exports.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
