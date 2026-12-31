"""Replay the shared-RAM system, cross-check independent pins and audit side effects."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest, version
from . import faults, firmware, system
from .audit import audit
from .generate import OUTPUTS, TOP


def run(work, profile, compiler, quick, orc):
    case = system.prepare(work, profile, rebuild=not quick, compiler=compiler)
    record = audit(case, inject_faults=not quick)
    record.update(vectors_sha256=digest(work/"vectors.jsonl"), manifest_sha256=digest(work/"project.json"),
                  firmware_sha256=sha256(firmware.image(profile)).hexdigest(),
                  phases=2*len(case.rows)-1, orc="not_run")
    if orc:
        proc = subprocess.run([orc, *case.args, "--sim", "vectors.jsonl", "--engine", "orc"],
                              cwd=work, capture_output=True, text=True, timeout=30)
        if (proc.returncode != 1 or proc.stdout or
                "E_TARGET: LLVM ORC does not support memory cells" not in proc.stderr):
            raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
        record["orc"] = proc.stderr.strip()
    if profile == "poll_retry" and not quick:
        record["source_faults"] = faults.run(work, compiler, case)
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=system.DEFAULT)
    cli.add_argument("--profile", choices=firmware.PROFILES)
    cli.add_argument("--quick", action="store_true", help="skip rebuilding firmware and fault injections")
    cli.add_argument("--orc", type=Path, help="check rejection of native memories")
    cli.add_argument("--export", type=Path, help="retain one new directory per profile")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    if args.json and args.json.resolve() in (compiler, orc):
        cli.error("choose a separate results path")
    tools = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
    if orc:
        tools["orc_sha256"] = digest(orc)
    if not args.quick:
        tools.update(clang=version("clang", "--version"), linker=version("ld.lld-21", "--version"))
    cases = {}
    profiles = (args.profile,) if args.profile else firmware.PROFILES
    for profile in profiles:
        with TemporaryDirectory(prefix="xumi-n4b-") as tmp:
            work = args.export/profile if args.export else Path(tmp)
            record = run(work, profile, compiler, args.quick, orc)
            cases[profile] = record
            print(profile, record["samples"], "cycles,", record["cpu"]["retired"], "retired,",
                  record["memory"]["collisions"], "contested,", record["cpu"]["irq_count"], "IRQ", flush=True)
    if digest(compiler) != tools["xumi_sha256"] or (orc and digest(orc) != tools["orc_sha256"]):
        raise ValueError("compiler changed during replay")
    result = dict(top=TOP, tools=tools, rebuilt=not args.quick, engine="interpreter",
                  outputs=len(OUTPUTS), bits=sum(OUTPUTS.values()), projects=cases)
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
