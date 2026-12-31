"""Move the leaf library physically without editing an importing Xumi file."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from .migration import CANDIDATE, NAMES, execute, project
from .system import digest


def compile_at(work, binary, args, label):
    cmd = [binary, *args]
    mapping = execute(work, [*cmd, "--emit", "map"])
    path = work / f"{label}.json"
    path.write_bytes(mapping)
    source_map = json.loads(mapping)
    expected = {"N5Dot": "N5Dot"}
    for i in range(8):
        expected[f"N5Dot.p{i}"] = NAMES[0]
        expected[f"N5Dot.p{i}.mul"] = NAMES[1]
    if source_map["paths"] != expected or len(source_map["sources"]) != 5:
        raise ValueError("hierarchy or source list changed")
    for name, checksum in source_map["sources"].items():
        if digest(work / name) != checksum:
            raise ValueError(f"incorrect source hash for {name}")
    sv = work / f"{label}.sv"
    sv.write_bytes(execute(work, [*cmd, "--emit", "sv"]))
    verified = json.loads(execute(work, [*cmd, "--verify-map", path, "--verify-sv", sv]))
    if verified != dict(ok=True, top="N5Dot", verified=["map", "sv"]):
        raise ValueError(verified)
    hardware = {}
    for fmt in ("v", "sv", "rtlil", "gates"):
        data = execute(work, [*cmd, "--emit", fmt, "--no-source-comments"])
        hardware[fmt] = sha256(data).hexdigest()
    return source_map, hardware


def check(work, binary):
    work.mkdir(parents=True)
    args = project(work)
    original, old_hw = compile_at(work, binary, args, "old")
    (work / "relocated").mkdir()
    (work / "primitives").rename(work / "relocated/arith")
    args[-1] = "math.mul=relocated/arith/entry.xum"
    moved, new_hw = compile_at(work, binary, args, "new")
    if old_hw != new_hw or original["outputs"]["sv"] == moved["outputs"]["sv"]:
        raise ValueError("expected only source comments to change in SV")
    expected = {name.replace("primitives/", "relocated/arith/"): checksum
                for name, checksum in original["sources"].items()}
    if moved["sources"] != expected:
        raise ValueError("relocation changed source bytes")
    result = subprocess.run([binary, *args, "--verify-map", "old.json", "--verify-sv", "old.sv"],
                            cwd=work, capture_output=True, timeout=60)
    if not result.returncode or b"E_STALE_MAP" not in result.stderr or b"relocated/arith/" not in result.stderr:
        raise ValueError(f"old map escaped verification: {result.stderr[:400]}")
    return dict(compiler=digest(binary), sources=len(expected), paths=len(moved["paths"]),
                hardware=old_hw, old_map="E_STALE_MAP")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--compiler", type=Path, default=CANDIDATE)
    args = parser.parse_args()
    result = check(args.out.resolve(), args.compiler.resolve())
    (args.out / "relocate.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
