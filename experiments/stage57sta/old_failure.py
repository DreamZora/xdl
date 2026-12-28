"""Preserve the old rejection and its raw observations. Never synthesize a passing report."""
from decimal import Decimal
from hashlib import sha256
import re
import sys

from .reference import CORNERS, SLOW, digest, reference, require

# Use the pinned analyzer without the CLI's automatic removal of work on failure.
PROBE = """
from argparse import Namespace
from pathlib import Path
import sys
from xdl_tools.clockpaths.__main__ import analyze
args = Namespace(source=Path('level.xdl'), compiler=Path(sys.argv[1]), liberty=Path(sys.argv[2]),
                 lib=[], library=[], timing=['generated.xdlt'], params=[], relation=Path('generated.toml'),
                 corner=sys.argv[3:], verify_report=None, out=Path('unexpected'))
work = Path('failed')
work.mkdir()
try:
    analyze(args, work)
except ValueError as exc:
    print(str(exc), file=sys.stderr)
    raise SystemExit(2)
raise SystemExit('expected rejected path')
"""


def reproduce(old, exe, libs, run, command):
    error = "E_SLACK: LevelBridge.sampled stage 2 max"
    run(old, [*command, "--out", "divide"], status=2, error=error)
    run(old, [sys.executable, "-E", "-S", "-c", PROBE, exe, libs, *CORNERS], status=2, error=error)
    require(not (old/"divide").exists() and not (old/"unexpected").exists(), "rejected report was delivered")
    folder = old/"failed"
    data = (folder/(SLOW+".log")).read_text().split("QUERY ")[-1]
    require(data.startswith("dut/g21/Q dut/g22/D max\n"), "unexpected failing endpoint")
    arrival, required, slack = [re.search(rf"^\s*([\d.]+)\s+{label}", data, re.M)[1]
                                 for label in ("data arrival time", "data required time", "slack")]
    diff = (Decimal(slack) - (Decimal(required)-Decimal(arrival))) * 10**6
    require(diff == 3, "unexpected discrepancy")
    return dict(code="E_SLACK", corner=SLOW, arrival_ns=arrival, required_ns=required, slack_ns=slack,
                delta_fs=int(diff))


def raw_points(raw):
    """Read the old OpenSTA observations even when the adapter withheld a report."""
    points = []
    for i, block in enumerate(raw.split("QUERY ")[1:]):
        start, end, mode = block.splitlines()[0].split()
        require(block.splitlines()[1] == f"OBSERVED {start} {end}", "endpoint mismatch")
        launch, capture = re.findall(r"^\s*[\d.]+\s+([\d.]+)\s+clock clk_", block, re.M)
        slack, status = re.findall(r"^\s*([-\d.]+)\s+slack \((\w+)\)", block, re.M)[0]
        points.append(["LevelBridge.sampled", str(1+i//2), mode, start, end, status, launch, capture, slack])
    return points


def old_files(old, report):
    folder = old/"failed"
    for file, checksum in report["artifacts"].items():
        if file.endswith((".log", ".tcl")):
            continue
        require(digest(folder/file) == checksum, file)
    logs = {}
    for corner in CORNERS:
        raw = (folder/(corner+".log")).read_text()
        require(raw_points(raw) == reference("divide", corner), (corner, "old observations changed"))
        token = raw.splitlines()[0].split()[1]
        require(raw.count("OBSERVED ") == 4 and raw.count("MISSING") == 0 and raw.endswith(f"END {token}\n"),
                (corner, "invalid old log"))
        for suffix in (".log", ".tcl"):
            file = corner+suffix
            content = (folder/file).read_bytes().replace(token.encode(), b"TOKEN")
            require(sha256(content).hexdigest() == report["artifacts"][file], file)
        logs[corner] = report["artifacts"][corner+".log"]
    return logs
