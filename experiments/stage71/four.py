"""Capture the independent four-state controls for a delivered Xumi program."""
import argparse
import json
from pathlib import Path
from shutil import which

from ..stage33b.__main__ import digest, run
from ..stage42four import CASES, source, vectors
from ..stage42four.__main__ import fingerprint, observe
from . import archive, require, save


def capture(compiler, out):
    out.mkdir(parents=True)
    tools = {k: Path(which(k)) for k in ("yosys", "yosys-abc", "iverilog", "vvp")}
    for k in ("techmap.v", "simlib.v"):
        tools[k] = tools["yosys"].parent.parent / "share/yosys" / k
    identities = {k: digest(p) for k, p in tools.items()}
    original = archive.reference("stage42four")
    require(identities == original["tools"], "42four: tool mismatch")
    cases, patterns = {}, [{}]
    for args in CASES:
        edge, writes, depth = args
        name = f"{edge}-{writes}-4x{depth}"
        work = out / name
        work.mkdir()
        (work/"Ram.xum").write_text(source(edge, writes))
        rows, raw, _ = vectors(*args)
        case = dict(source=digest(work / "Ram.xum"), vectors=fingerprint(rows),
                    oracle=fingerprint(raw), cycles=sum(len(v.splitlines()) for v in rows.values()))
        old = original["cases"][name]
        require(case == {k: old[k] for k in case}, f"changed input or oracle for {name}")
        run(work, compiler, "Ram.xum", "-P", "W=4", "-P", f"D={depth}", "--emit", "rtlil", "-o", "ram.il")
        case["default"] = observe(work, "default", args, tools["simlib.v"], patterns,
                                  forwarded_z=writes == "whole")
        cases[name] = case
    result = dict(compiler=digest(compiler), tools=identities, cases=cases, patterns=patterns)
    save(out / "results.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    kit = args.kit.resolve(strict=True)
    release = json.loads((kit/"release.json").read_bytes())
    compiler = kit / "xumi"
    require(digest(compiler) == release["sha256"]["xumi"], "kit program mismatch")
    result = capture(compiler, args.out)
    require(result["compiler"] == release["sha256"]["xumi"], "program changed during replay")
    result["revision"] = release["commit"]
    save(args.out/"reference.json", result)


if __name__ == "__main__":
    main()
