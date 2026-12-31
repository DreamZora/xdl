"""Two-state reset base, one-step induction and counterexamples for the public streams."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run
from . import HERE, cases
from .runner import matrix, prepare


def obligations(legacy):
    for case, _ in cases():
        if not legacy:
            yield case.key, "native/correct"
            if case.key == "PatchRange_N9":
                yield case.key, "native/layout"
        if case.name == "ClaimSet":
            yield case.key, "compact/correct"
            if not legacy:
                yield case.key, "native-compact/correct"
            if case.key == "ClaimSet_N8":
                yield case.key, ("plain" if legacy else "native")+"/priority"


def script(top, fault):
    start = (f"read_rtlil left.il; rename {top} reference; read_rtlil right.il; "
             f"miter -equiv -flatten reference {top} check; hierarchy -top check; opt; ")
    if fault:
        return (start + "sat -seq 3 -set-at 1 in_rst 1 -prove-skip 1 -prove trigger 0 "
                "-falsify -show-inputs -show-outputs -timeout 30")
    # Same inputs at both interfaces. No equality assumption about internal state.
    return (start +
            "sat -seq 2 -set-at 1 in_rst 1 -set-at 2 trigger 0 -show trigger -timeout 30; "
            "sat -seq 2 -set-at 1 in_rst 1 -prove-skip 1 -prove trigger 0 -verify -timeout 30; "
            "sat -seq 2 -set-at 1 trigger 0 -prove-skip 1 -prove trigger 0 -verify -timeout 30")


def emit(work, exe, entry, name, evidence):
    case, variant, _, change = entry
    cmd, _ = prepare(work, exe, case, variant, change)
    text = success(invoke(work, cmd, "--emit", name))
    path = work/"result.il"
    path.write_text(text)
    require(digest(path) == evidence["hardware"][name]["sha256"], "not the replayed output")
    return text


def pair(work, entry, left, right):
    case, _, _, change = entry
    (work/"left.il").write_text(left)
    (work/"right.il").write_text(right)
    statement = script(case.name, bool(change))
    log = run(work, "yosys", "-p", statement, timeout=110)
    if change:
        require(log.count("SAT proof finished - model found: FAIL!") == 1, log[-900:])
    else:
        require(log.count("SAT solving finished - model found:") == 1, "vacuous premise")
        require(log.count("SAT proof finished - no model found: SUCCESS!") == 2, log[-900:])
    require(log.count("Import proof-constraint:") == 2, "missing proof steps")
    return dict(reference=digest(work/"left.il"), trial=digest(work/"right.il"),
                outcome="counterexample" if change else "reset+induction")


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, required=True)
    p.add_argument("--legacy", action="store_true")
    p.add_argument("--json", type=Path)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    exe = args.compiler.resolve(strict=True)
    reference = HERE/("legacy.json" if args.legacy else "results.json")
    evidence = json.loads(reference.read_bytes())["rows"]
    entries = dict(matrix(args.legacy))
    checks = {}
    report = dict(program=digest(exe), yosys=version("yosys", "-V"), checks=checks)
    with TemporaryDirectory(prefix="xumi-52-proof-") as tmp:
        work = Path(tmp)
        for key, mode in obligations(args.legacy):
            lhs, rhs = key+"/plain/correct", key+"/"+mode
            for fmt in ("rtlil", "gates"):
                left = emit(work, exe, entries[lhs], fmt, evidence[lhs])
                right = emit(work, exe, entries[rhs], fmt, evidence[rhs])
                name = rhs+"/"+fmt
                checks[name] = pair(work, entries[rhs], left, right)
                print(name, checks[name]["outcome"], flush=True)
    require(digest(exe) == report["program"], "program changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        prior = json.loads((HERE/("proof-old.json" if args.legacy else "proof.json")).read_bytes())
        print("different build", report["program"] != prior["program"])
        require({**report, "program": prior["program"]} == prior, "proof changed")


if __name__ == "__main__":
    main()
