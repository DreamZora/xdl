"""Recreate inputs offline and optionally compare the independent hardware report."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...mcu.replay import files
from ...stage7d.measure import digest
from ...stage8a.system_netlist import TARGETS
from . import IMAGES, mcu, prepare, vectors_text
from .audit import check
from .endpoints import suite


def verify_case(work, name, report):
    case = prepare(work, *name.split("/"))
    ref = case.reference
    observation = check(case, case.rows)
    original = case.record
    additions = {k: v for k, v in files(work).items() if k not in original["sources"]}
    expected = dict(samples=case.samples, scan=mcu.SIZE//4, vectors_sha256=digest(work/"vectors.jsonl"),
                    final_sha256=sha256(ref.final).hexdigest())
    if report["inputs"][name] != expected:
        raise ValueError(f"{name}: different stimuli or memory bytes")
    project = report["projects"][name]
    replies = {(e.port, e.op) for e in ref.events}
    if ("s0", "F") not in replies or ("s1", "W") not in replies:
        raise ValueError(f"{name}: missing firmware execution")
    children = original["children"]+3
    # Each MCU has one ALU, decoder, immediate generator and byte lane.
    criteria = dict(children=children, clock_bindings=children-4, memory_bits=16384,
                    storage_sources=additions, sta="not_run", resets=list(ref.resets),
                    images={k: digest(work/path) for k, path in IMAGES.items()},
                    manifest_sha256=original["manifest_sha256"], engine="interpreter",
                    firmware_sha256=original["firmware"]["image_sha256"],
                    fetches=sum(e.op == "F" for e in ref.events),
                    errors=sum(e.port == "m1" for e in ref.events),
                    reads=sum(e.port == "s1" and e.op == "R" for e in ref.events),
                    writes=sum(e.port == "s1" and e.op == "W" for e in ref.events),
                    observations_sha256=sha256(json.dumps(observation, sort_keys=True).encode()).hexdigest())
    for key, wanted in criteria.items():
        if project[key] != wanted:
            raise ValueError(f"{name}: changed {key}")
    if "E_TARGET: LLVM ORC does not support memory cells" not in project["orc_rejection"]:
        raise ValueError(f"{name}: missing explicit rejection")


def compare_hardware(report, hardware):
    if report["inputs"] != hardware["inputs"] or (
            report["tools"]["compiler_sha256"] != hardware["tools"]["compiler_sha256"]):
        raise ValueError("different compiler or vectors for hardware replay")
    for label in ("irq", "poll"):
        project = hardware["projects"]["r6a2/"+label]
        for target in ("sv", "v"):
            if project[target]["sha256"] != report["edits"][label]["outputs"][target]:
                raise ValueError(f"{label}: different {target} for CLI and image edit")


def review(report):
    names = {f"{stage}/{profile}" for stage, profiles in mcu.PROFILES.items() for profile in profiles}
    if set(report["inputs"]) != names or set(report["projects"]) != names:
        raise ValueError("expected all ten firmware configurations")
    for name in sorted(names):
        with TemporaryDirectory() as tmp:
            verify_case(Path(tmp), name, report)
    for unit in ("BootRom", "ScratchRam"):
        endpoint = report["endpoints"][unit]
        rows = suite(unit == "BootRom")
        encoded = vectors_text(SimpleNamespace(vectors=rows)).encode()
        if (len(rows) != endpoint["samples"] or set(endpoint["targets"]) != set(TARGETS)
                or sha256(encoded).hexdigest() != endpoint["vectors_sha256"]):
            raise ValueError(f"{unit}: different endpoint coverage")
    edits = report["edits"]
    for label in ("unchanged", "restore_code", "restore_data"):
        if edits[label]["outputs"] != edits["irq"]["outputs"]:
            raise ValueError(f"{label}: failed rollback")
    for label, symbol, unit in (("poll", "CODE", "BootRom"), ("guard", "DATA", "ScratchRam")):
        if (edits[label]["rejected_map"] != symbol or edits[label]["plan_reused"]
                or edits[label]["rebuilt"] != sorted(("NativeMcu", unit))
                or edits[label]["outputs"] == edits["irq"]["outputs"]):
            raise ValueError(f"{label}: wrong invalidation")
    if edits["invalid"]["code"] != "E_IMAGE" or edits["repair"]["outputs"] != edits["guard"]["outputs"]:
        raise ValueError("missing failed edit or repair")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, default=mcu.ARCHIVE/"storage-system.json")
    parser.add_argument("--hardware", type=Path)
    args = parser.parse_args()
    report = json.loads(args.json.read_text())
    review(report)
    if args.hardware:
        compare_hardware(report, json.loads(args.hardware.read_text()))
    print("native MCU report PASS")
