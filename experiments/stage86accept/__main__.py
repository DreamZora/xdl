"""Recheck the frozen SerialPort exercise. All writes go to temporary copies."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import build, digest, encoded
from . import apply, cases, HERE, HOLDOUT, lsp, replay

MODES = ("process", "snapshot", "persistent")
SEAL = "fee06857513452cf52caa8eb09c188cc39c19926eb78bf5b85e16766552609d2"
RC2 = "d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168"
TOOLS = "bf08fc42b2481f85dfdb14b91332ca61fca76818e1ae82366e34e876ebf32168"
# Navigation recovery fix f57eb3a3 is a separate replay, never a new answer.
RECOVERY = "ac22a269e4552e9e8472aa4d1def3037d36b29373305ba6514ed8ca5cc205cb2"
UNIT_TRAVERSAL = "d8922735b007514b90d97378b4ff8a2ee3693d40f5c3cd10134ac1cde87844f1"
FIRST = "9a20f234d9eb8c11564e411afdd483aac0eb4e47ad3588927e7dbebb5cb708fe"


def seal():
    require(digest(HOLDOUT / "SHA256SUMS") == SEAL and digest(HERE / "first.py") == FIRST,
            "holdout manifest or independent answer changed")
    subprocess.run([sys.executable, "-B", HOLDOUT / "verify.py"], check=True,
                   capture_output=True, timeout=30)


def tools():
    return sha256(encoded({str(p): digest(p) for p in Path("xdl_tools").rglob("*.py")})).hexdigest()


def circuits(exe, initial, work, records):
    from .hardware import check
    changed = shutil.copytree(initial, work / "modified")
    apply(changed, cases(initial, True)["modified"])
    build(changed / "xdl.toml", exe, write_lock=True)
    require(digest(changed / "xdl.lock") == records["edits"]["modified"]["project"]["lock"],
            "hardware inputs do not match modified lock")
    result = {}
    for mode in ("initial", "modified", "disabled"):
        directory = work / ("hardware-" + mode)
        directory.mkdir()
        project = initial if mode == "initial" else changed
        result[mode] = check(exe, project, mode, directory)
    for fmt, row in result["disabled"]["outputs"].items():
        original = result["initial"]["outputs"][fmt]
        current = result["modified"]["outputs"][fmt]
        require(row["trace"] == original["trace"] != current["trace"]
                and row == dict(current, trace=original["trace"]), fmt)
    return result


def run(exe, *, skip_hardware=False):
    seal()
    observed = tools()
    require(digest(exe) == RC2 and observed in (TOOLS, RECOVERY, UNIT_TRAVERSAL),
            "expected RC2 and a recorded editor revision")
    with TemporaryDirectory(prefix="holdout ") as tmp:
        work = Path(tmp)
        result = dict(seal=SEAL, first=FIRST, compiler=RC2, tools=observed)
        result["sequence"] = replay.run(exe, work)
        initial = shutil.copytree(HOLDOUT / "project", work / "initial")
        result["lsp"] = {mode: lsp.check(exe, initial, mode) for mode in MODES}
        require(all(log == result["lsp"]["process"] for log in result["lsp"].values()),
                "LSP modes differ")
        if not skip_hardware:
            result["hardware"] = circuits(exe, initial, work, result["sequence"])
    seal()
    require(digest(exe) == RC2 and tools() == observed, "compiler or project tools changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="compare with the recorded run")
    parser.add_argument("--skip-hardware", action="store_true")
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), skip_hardware=args.skip_hardware)
    if args.check:
        recorded = json.loads((HERE / "results.json").read_bytes())
        require(recorded["tools"] == TOOLS, "wrong original editor")
        recorded["tools"] = report["tools"]
        if args.skip_hardware:
            del recorded["hardware"]
        require(report == recorded, "different SerialPort acceptance results")
    sys.stdout.buffer.write(encoded(report))
