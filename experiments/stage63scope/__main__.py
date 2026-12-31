"""Check one candidate against the same clock × edge × port cases."""

import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .cases import Case, ROOT, projects, rejected


def required_reason(name, case, pin, clock, edge):
    owners = [r for r in case.domains.values() if r.pin == pin]
    if not owners:
        return "expected a "
    if any(r.mode != "sync" for r in owners):
        return "asynchronous assertion"
    owner, = owners
    if owner.edge == "both":
        return "single active clock edge"
    if (owner.clock, owner.edge) != (clock, edge):
        return f"expected reset budget relative to {owner.edge}({owner.clock})"
    if not owner.registers and name != "ram":
        return "no state or clocked memory"
    return None


def check(work, compiler, keyword):
    accepted = {}
    refusals = Counter()
    timing_files = {}
    for name, case in projects():
        if name == "data":
            # Keep module, top-level port names, timing file and port widths
            # identical to the Short fixture. Only the reset role changes.
            src = case.sources["Data.xum"].replace("module Data(", "module Short(")
            case = Case({"Short.xum": src}, {})
        cmd = case.command(work, compiler)
        graph = json.loads(subprocess.check_output([*cmd, "--emit", "ir"], cwd=work, timeout=10))
        top = graph.get("top") or graph["module"]
        clocks = sorted({r.clock for r in case.domains.values()} or {"clk"})
        pins = sorted({r.pin for r in case.domains.values()} | set(case.extra_pins) or {"rst"})
        lines = [f"timing for {top} {{"]
        lines += [f"    clock {clock} = {10*i}ns" for i, clock in enumerate(clocks, 1)]
        command = [*cmd, "--timing", "budget.xumt", "--emit", "timing"]
        for pin, clock, edge in product(pins, clocks, ("rising", "falling")):
            line = f"    {keyword} {pin} relative {edge}({clock}) min 100ps max 0.2ns"
            text = "\n".join(lines + [line, "}", ""])
            (work / "budget.xumt").write_text(text)
            if name in ("rising", "data"):
                timing_files[name, edge] = text
            reason = required_reason(name, case, pin, clock, edge)
            is_data = name == "data" and keyword == "input"
            if reason and not is_data:
                message = rejected(work, command, "E_TIMING_TARGET")
                if reason not in message or not message.startswith(f"budget.xumt:{len(lines)+1}:"):
                    raise AssertionError((name, line, reason, message))
                refusals[name] += 1
                continue
            report = json.loads(subprocess.check_output(command, cwd=work, timeout=10))
            actual, = report["io_budgets"]
            expected = dict(clock=clock, port=pin, edge=edge, direction="input", width=1,
                            min_ns="1/10", max_ns="1/5")
            if not is_data:
                owner, = [r for r in case.domains.values() if r.pin == pin]
                expected.update(reset=True, active_high=owner.high,
                                register_bits=sum(owner.registers.values()), clocked_memories=int(name == "ram"))
            source, = actual.pop("sources")
            if (actual != expected or source["line"] != len(lines) + 1 or source["file"] != "budget.xumt"
                    or report["sta"] != "not_run" or pin in report["unconstrained_io"]):
                raise AssertionError((name, line, expected, report))
            accepted[f"{name}.{pin} {edge}({clock})"] = (
                "data" if is_data else [actual["register_bits"], actual["clocked_memories"]]
            )
    for edge in ("rising", "falling"):
        if timing_files["rising", edge] != timing_files["data", edge]:
            raise AssertionError("role mutation must reuse the exact same timing file")
    return {"accepted": accepted, "rejected": dict(refusals)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--keyword", required=True, choices=("input", "reset"))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = check(Path(tmp), args.compiler.resolve(), args.keyword)
    if args.compare and report != json.loads((ROOT / "results.json").read_bytes())[args.keyword]:
        raise SystemExit("candidate differs from the scope archive")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
