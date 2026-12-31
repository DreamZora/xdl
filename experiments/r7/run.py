"""Replay the cache handoff matrix and audit actual samples against independent peers."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..axi_lite.replay import simulation
from ..r6c import firmware
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from . import generate, system
from .audit import audit

CASES = tuple((m, p) for m in generate.MODES for p in firmware.PROFILES) + tuple(
    (m, "quiet") for m in generate.NEGATIVE)


def run(work, mode, profile, compiler, orc):
    case = system.prepare(work, mode, profile)
    rows = simulation(work, [compiler, *case.args], "interpreter", case.rows)
    result = audit(case, mode, rows)
    result["project_sha256"] = digest(work/"project.json")
    result["vectors_sha256"] = digest(work/"vectors.jsonl")
    result["rom_sha256"] = sha256(generate.image(profile)).hexdigest()
    if orc:
        proc = invoke(work, [orc, *case.args], "--sim", "vectors.jsonl", "--engine", "orc")
        if (proc.returncode != 1 or proc.stdout
                or "E_TARGET: LLVM ORC does not support memory cells" not in proc.stderr):
            raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
        result["orc_rejection"] = proc.stderr.strip()
    return result


def compare(records):
    for p in firmware.PROFILES:
        cases = [records[f"{m}/{p}"] for m in generate.MODES]
        if len({c["rom_sha256"] for c in cases}) != 1:
            raise ValueError(f"{p}: different firmware")
        if p != "race" and len({c["memory"]["ram_sha256"] for c in cases}) != 1:
            raise ValueError(f"{p}: different final RAM")
        for sample in cases:
            if sample["program"]["services"] != ([4, 2] if p == "retry" else [2]):
                raise ValueError(f"{p}: unexpected IRQ sequence")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=system.soc.DEFAULT)
    cli.add_argument("--orc", type=Path, help="check explicit memory rejection")
    cli.add_argument("--quick", action="store_true", help="handoff/retry and both counterexamples")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    tools = dict(xumi_sha256=digest(compiler))
    if orc:
        tools["orc_sha256"] = digest(orc)
    records = {}
    for mode, profile in (CASES[-3:] if args.quick else CASES):
        with TemporaryDirectory(prefix="xumi-cache-") as tmp:
            name = f"{mode}/{profile}"
            row = run(Path(tmp), mode, profile, compiler, orc)
            records[name] = row
            print(name, row["samples"], "cycles", row["cache"]["lower"], "words",
                  "exit", row["program"]["exit"], flush=True)
    if not args.quick:
        compare(records)
    if digest(compiler) != tools["xumi_sha256"] or (orc and digest(orc) != tools["orc_sha256"]):
        raise ValueError("compiler changed during replay")
    if args.json:
        if args.json.resolve() in (compiler, orc):
            cli.error("do not overwrite the compiler")
        args.json.write_text(json.dumps(dict(tools=tools, records=records), sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
