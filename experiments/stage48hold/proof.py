"""Bounded two-state equivalence on actual word and gate outputs, plus a failing control."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8a.tracking import DIRECT
from ..syntax.verify_rtl import run
from . import GROUPS, FILE, source, require, checksum, sealed


def script(fault):
    mode = "-falsify -show-inputs -show-outputs" if fault else "-verify"
    return ("read_rtlil explicit.il; rename Strip baseline; read_rtlil trial.il; "
            "miter -equiv -flatten baseline Strip pair; hierarchy -top pair; opt; "
            f"sat -seq 4 -set-at 1 in_rst 1 -prove-skip 1 -prove trigger 0 -timeout 30 {mode}")


def compare(work, compiler, groups, target):
    results = {}
    for mode in ("explicit", "candidate", "extend"):
        (work / FILE).write_text(source(groups, mode))
        text = success(invoke(work, [compiler, FILE, "-P", f"G={groups}"], "--emit", target))
        results[mode] = dict(sha256=checksum(text.encode()))
        if mode == "explicit":
            (work / "explicit.il").write_text(text)
            continue
        (work / "trial.il").write_text(text)
        fault = mode == "extend"
        statement = script(fault)
        log = run(work, "yosys", "-p", statement, timeout=60)
        marker = "model found: FAIL!" if fault else "no model found: SUCCESS!"
        require(log.count("SAT proof finished - " + marker) == 1 and
                log.count("Import proof-constraint:") == 3, f"unexpected SAT result {log[-1500:]}")
        results[mode].update(script=checksum(statement.encode()), outcome=marker)
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/p48/word/release/xumi"))
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    sealed()
    compiler = args.compiler.resolve(strict=True)
    report = dict(yosys=version("yosys", "-V"), compiler=digest(compiler), proofs={})
    with TemporaryDirectory(prefix="proof48-") as tmp:
        for g in GROUPS:
            for target in DIRECT:
                report["proofs"][f"{g}-{target}"] = compare(Path(tmp), compiler, g, target)
                print(g, target, "equivalent in frames 2..4, fault detected", flush=True)
    require(report["compiler"] == digest(compiler), "compiler changed")
    args.out.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
