"""Re-run the *opened* receipt task after mask and delay changes.

This is regression evidence, never an additional blind trial. The original
receipts, implementation digests, inputs and fault predictions stay frozen.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from .. import ADOPTED, snapshot
from .__main__ import ARCHIVE, CANDIDATE, FROZEN, HERE, ROOT, check, git_data, run


REVISION = "34b3450e1c75232344d2466a6f807ab9eae98f690613afaf0e836b09ca57227a"
REPLAY = HERE / "replay.json"
EDITS = {"XDelay.xdl": "delay", "XMaskMerge.xdl": "mask"}
CHANGED_CASES = {"mask", "delay", "library"}


def source_ids(library):
    """Accept a relocated installation only when its actual files agree."""
    base = CANDIDATE / "std"
    files = {p.name for p in base.iterdir()}
    check(files == {p.name for p in (library / "std").iterdir()}, "changed library inventory")
    result = {}
    for name in sorted(files):
        expected = git_data(FROZEN, base / name)
        if name in EDITS:
            changed = HERE.parent / EDITS[name] / "optimization" / "std" / name
            revised = git_data(REVISION, changed)
            check(expected != revised, f"unchanged optimization input {name}")
            expected = revised
        path = library / "std" / name
        check(path.read_bytes() == expected, f"unexpected source {path}")
        result[name] = sha256(expected).hexdigest()
    return result


def summarize(result, sources):
    original = json.loads(ARCHIVE.read_text())
    for key in ("verified_faults", "range_diagnostic", "samples"):
        check(result[key] == original[key], f"{key} differs from first trial")
    check(set(original["cases"]) == set(result["cases"]), "different workload")
    changes = {}
    for name, case in result["cases"].items():
        before = original["cases"][name]
        for field in ("notices", "source"):
            check(case[field] == before[field], (name, field))
        if name not in CHANGED_CASES:
            check(case == before, f"unexpected change to {name}")
        else:
            changes[name] = case["hardware"]
    return dict(original_sha256=sha256(ARCHIVE.read_bytes()).hexdigest(),
                inputs=sources, tools=result["tools"], hardware=changes,
                samples=result["samples"], replays=len(result["cases"]) * 4 * 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--library-root", type=Path, help="stage 92 library root (default: Git at e7146ae8)")
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    compiler = args.compiler.resolve()
    compiler_id = sha256(compiler.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp:
        if args.library_root is None:
            library = Path(tmp)
            snapshot(library, ADOPTED, "stdlib")
        else:
            library = args.library_root.resolve(strict=True)
        sources = source_ids(library)
        result = run(compiler, library)
        check(compiler_id == result["tools"]["compiler"], "compiler changed during replay")
        check(sources == source_ids(library), "library changed during replay")
    record = summarize(result, sources)
    if args.record:
        save_report(args.record, json.dumps(record, indent=2, sort_keys=True) + "\n")
    else:
        expected = json.loads(REPLAY.read_text())
        if expected["tools"] != record["tools"]:
            print("tool identities changed", record["tools"])
        check({**expected, "tools": record["tools"]} == record, "regression archive differs")
    print(f"Opened task replay: {record['replays']} netlists, {record['samples']} samples per replay")


if __name__ == "__main__":
    main()
