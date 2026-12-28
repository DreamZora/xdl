"""Preserve direct stage reports and one copy of each distinct digital pin trace."""
import argparse
from base64 import b64decode, b64encode
import gzip
from hashlib import sha256
import json
from pathlib import Path

from ..r8.hardware.pins import inspect as generic
from ..stage33a.pins import inspect as ecp5
from ..stage33b.oracle import check, receive
from . import R8, load, require
from .evidence import validate

FILES = ("hardware/sv/raw.txt", "ecp/rtl.txt", "ice/nominal/raw.log", "ice/nominal/reexport.log")
CASES = ("nominal", "swap", "fast")


def pack(work, out):
    record = load(work / "results.json")
    validate(record)
    require("package" in record and not record["quick"], "only full package evidence")
    raw = {name: (work / name).read_text() for name in (*record["reports"], *FILES)}
    for name in CASES:
        path = work / "ice" / name
        raw[name] = dict(trace=(path / "decoded.log").read_text(),
                         image=b64encode((path / "pins.bin").read_bytes()).decode())
    trace = raw["hardware/sv/raw.txt"]
    for target in ("sv", "v", "rtlil", "gates"):
        for phase in ("raw", "mapped"):
            require((work / "hardware" / target / (phase+".txt")).read_text() == trace,
                    "generic waveform lost")
    for phase in ("mapped", "packed"):
        require((work / "ecp" / (phase+".txt")).read_text() == raw["ecp/rtl.txt"], "ECP5 waveform lost")
    for phase in ("rtl", "mapped", "routed"):
        require((work / "ice/nominal" / (phase+".log")).read_text() == raw["nominal"]["trace"],
                "HX1K waveform lost")
    out.mkdir(parents=True)
    (out / "results.json").write_bytes((work / "results.json").read_bytes())
    (out / "raw.json.gz").write_bytes(gzip.compress(json.dumps(raw, sort_keys=True).encode(), mtime=0))


def audit(folder):
    result = load(folder / "results.json")
    validate(result)
    require("package" in result and not result["quick"], "not a full run")
    raw = json.loads(gzip.decompress((folder / "raw.json.gz").read_bytes()))
    require(set(raw) == set(result["reports"]) | set(FILES) | set(CASES), "incomplete evidence")
    for name, sha in result["reports"].items():
        require(sha256(raw[name].encode()).hexdigest() == sha, f"altered {name}")
    reference = load(R8 / "results.json")
    del reference["engines"]["orc"]
    require(json.loads(raw["machine/r8.json"]) == reference, "different firmware observations")
    for name in ("machine", "short"):
        require(json.loads(raw[name+"/results.json"]) == result[name], "changed "+name)
    require(generic(raw["hardware/sv/raw.txt"]) == result["hardware"]["pins"], "generic pins")
    require(ecp5(raw["ecp/rtl.txt"]) == result["ecp"]["pins"], "ECP5 pins")
    ice = result["ice"]
    for name, row in ice["cases"].items():
        blob = raw[name]
        require(sha256(b64decode(blob["image"], validate=True)).hexdigest() == row["bitstream"]
                and sha256(blob["trace"].encode()).hexdigest() == row["decoded"]
                and check(blob["trace"]) == row["first"], f"lost HX1K {name} fault or trace")
    require(receive(raw["nominal"]["trace"]) == ice["uart"], "different serial data")
    for name in ("raw", "reexport"):
        require(check(raw["ice/nominal/"+name+".log"]) == ice[name], "lost model difference")
    return result


def compare(a, b):
    """Compare all deterministic observables. Timing measurements remain per run."""
    for group in ("firmware", "rejected", "unsupported", "edits", "references", "ecp", "ice"):
        require(a[group] == b[group], f"different {group} result")
    for key in ("images", "assets", "control", "firmware", "code", "data"):
        require(a["short"][key] == b["short"][key], f"different firmware {key}")
    for name in ("handoff", "off", "paused"):
        left, right = (r["machine"]["measurements"][name] for r in (a, b))
        for key in ("events", "expanded", "stimulus", "output"):
            require(left[key] == right[key], f"different {name} {key}")
    for key in ("links", "gpio", "lost", "pins"):
        require(a["hardware"][key] == b["hardware"][key], f"different hardware {key}")
    for name in ("sv", "v", "rtlil", "gates"):
        old, new = (r["hardware"] for r in (a, b))
        require(old["exports"][name]["sha256"] == new["exports"][name]["sha256"],
                f"different {name} output")
        for key in ("clocks", "guards", "flops", "combinational", "cells"):
            require(old["targets"][name][key] == new["targets"][name][key], f"different {name} {key}")
    return dict(netmap_changed=a["hardware"]["netmap"] != b["hardware"]["netmap"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--from-run", type=Path)
    cli.add_argument("--against", type=Path, help="compare against another full archive")
    args = cli.parse_args()
    if args.from_run:
        pack(args.from_run, args.archive)
    result = audit(args.archive)
    print(result["package"])
    if args.against:
        baseline = audit(args.against)
        print(baseline["package"], compare(baseline, result))


if __name__ == "__main__":
    main()
