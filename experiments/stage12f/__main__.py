"""Run the fixed hardware, compare independent first differences, then audit coverage."""

import argparse
from functools import partial
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from xumi_tools.observe import Difference
from ..conv import project as conv
from ..interrupts import local
from ..round1.monitor.cases import IRQ, control
from ..round2.monitor import runner
from ..stage5.runner import edit
from ..stage7d.measure import digest, version
from ..stage8b.simulation.runner import events, prepare
from ..stage8b.storage.rtl import bits
from . import bindings, cases


def compare(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: expected {expected}, got {actual}")


def failure(fn, actual, reference):
    try:
        fn(actual, reference)
    except Difference as diff:
        return dict(key=list(diff.key), rule=diff.rule, **diff.masks)
    return None


def replay(work, command, widths, rows, fault_rows, mutations, checks):
    """The old trace reader validates the whole stream. Only then score differences."""
    sources = runner.sources(work)
    actual = runner.trace(work, command, rows, widths)
    runner.pins(actual, rows)
    coverage = {name: check(actual, rows) for name, check in checks.items()}
    report = dict(samples=len(rows), inputs=digest(work / "vectors.jsonl"), sources=sources,
                  coverage=coverage, fault_samples=len(fault_rows), faults={})
    for name, (filename, old, new, key) in mutations:
        path = work / filename
        original = path.read_text()
        path.write_text(edit(original, old, new))
        try:
            observed = runner.trace(work, command, fault_rows, widths)
        finally:
            path.write_text(original)
        pins = runner.failure(runner.pins, observed, fault_rows)
        compare(name, pins, {"rule": "pin", "key": list(key)})
        hits = {k: failure(check, observed, fault_rows) for k, check in checks.items()}
        for scope, hit in hits.items():
            expected = None if scope == "write" and name == "tail_k" else list(key)
            compare(f"{scope}.{name}", hit and hit["key"], expected)
        if "trap" in checks:
            legacy = runner.failure(control, observed, fault_rows)
            compare(f"legacy.{name}", legacy and legacy["key"], list(cases.IRQ_FAULTS[name][-1]))
            hits["legacy"] = legacy
        line = original[:original.index(old)].count("\n") + 1
        report["faults"][name] = dict(file=filename, line=line, pins=pins["key"], **hits)
    report["fault_inputs"] = digest(work / "vectors.jsonl")
    compare("restored sources", runner.sources(work), sources)
    return report, actual


def batch_run(work, binary):
    spec = cases.batch
    rows = list(spec.frames())
    report, actual = replay(work, cases.project(work, binary, spec), spec.OUTPUTS,
                            rows, rows, spec.FAULTS.items(), dict(stream=bindings.batches))
    report["prefix"] = spec.audit(actual)
    compare("batch prefix", report["prefix"], spec.audit(rows))
    report["prefix_status"] = {
        str(n): bindings.batches(actual[:n], rows[:n])["bytes"]["status"]
        for n in (1, 2, 3, 9, 17)
    }
    report["legacy"] = cases.legacy(binary)
    return report


def conv_run(work, binary):
    checks = dict(write=bindings.writeback, with_tiles=partial(bindings.writeback, tiles=True))
    report, _ = replay(work, conv.materialize(work, binary), conv.OUTPUTS,
                       cases.conv_rows(False), cases.conv_rows(True), cases.conv_mutations(), checks)
    return report


def irq_run(work, binary):
    rows, _ = IRQ.suite()
    report, _ = replay(work, cases.project(work, binary, IRQ), local.OUTPUTS, rows, rows,
                       cases.irq_mutations(), dict(trap=bindings.irq))
    return report


def ram_run(work, binary):
    case = cases.RAM
    rows, widths = case.rows(), case.ports[1]
    reference = [(r["inputs"], r["after"], r["before"]) for r in rows]
    report = dict(samples=len(rows), faults={})
    original = cases.ram_source()
    for name, mutation in [("clean", None), *cases.RAM_FAULTS.items()]:
        expected_bits = expected_plain = None
        source = original
        if mutation:
            replacement, (value, known), masks, expected_plain = mutation
            source = edit(source, cases.RAM_SITE, replacement)
            changed = dict(value=value, known=known)
            expected_bits = 3, "after", "q", "x1x1x1x1", bits(changed, 8)
        command = prepare(work, binary, case, source)
        events(work, command, rows, widths, detailed=False, expected=expected_plain)
        raw = events(work, command, rows, widths, expected=expected_bits)
        # The independent 8b comparator has checked the complete JSONL stream,
        # including serial numbers, unknown payload bits and completion record.
        values = [json.loads(line)["after"] for line in raw.splitlines()[:-1]]
        observed = [(row["inputs"], values[2*i+1], values[2*i]) for i, row in enumerate(rows)]
        if mutation:
            diff = failure(bindings.ram, observed, reference)
            compare(name, diff, dict(key=[3, "after", "q", dict(value=85, known=85), changed],
                                     rule="known", lost=masks[0], gained=masks[1], changed=masks[2]))
            report["faults"][name] = dict(bits=diff, plain=list(expected_plain))
        else:
            report.update(coverage=bindings.ram(observed, reference), sources=runner.sources(work),
                          inputs=digest(work / "events.jsonl"))
    return report


def validate(report):
    """Also used offline to reject missing coverage or incomplete matrices."""
    batch, conv, ram, irq = (report[k] for k in ("batch", "conv", "ram", "irq"))
    for group, samples, names in ((batch, 685, cases.batch.FAULTS),
                                  (conv, 6770, cases.WRITEBACK), (ram, 114, cases.RAM_FAULTS),
                                  (irq, 767, cases.IRQ_FAULTS)):
        compare("samples", group["samples"], samples)
        compare("fault inventory", set(group["faults"]), set(names))
    compare("trap", irq["coverage"]["trap"], dict(stalls=24, irq=12, exceptions=3, cancelled=1))
    compare("finite prefixes", batch["prefix_status"],
            {"1": "untriggered", "2": "pending", "3": "premise_absent",
             "9": "observed", "17": "cancelled"})
    b = batch["coverage"]["stream"]
    c = conv["coverage"]["write"]
    compare("additional operands", conv["coverage"]["with_tiles"], c)
    keys = "accepted delivered stalls stalled_last held_cancelled completions resets".split()
    compare("batch", [b[k] for k in keys], [294, 292, 147, 36, 1, 101, 2])
    compare("conv", [c[k] for k in keys], [1506, 525, 453, 18, 1, 3, 5])
    keys = "credited debited cancelled pending attempts breaks drains premise_absent peak_wait".split()
    compare("bytes", [b["bytes"][k] for k in keys], [428, 427, 1, 0, 92, 89, 3, 576, 1])
    compare("words", [c["words"][k] for k in keys], [541, 525, 16, 0, 140, 86, 54, 453, 16])
    compare("inactive half", b["half_inactive"], 943)
    compare("known masks", ram["coverage"], dict(known=215, partial=10, unknown=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    parser.add_argument("--verify", action="store_true",
                        help="compare design, stimuli, coverage and failures with the archive")
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    archive = Path(__file__).with_name("results.json")
    if args.json and args.json.resolve() in (binary, archive.resolve()):
        parser.error("choose a report path distinct from compiler and reference archive")
    report = dict(compiler=digest(binary), version=version(binary, "--version"),
                  python=platform.python_version(), engine="interpreter")
    for group, task in (("batch", batch_run), ("conv", conv_run), ("ram", ram_run), ("irq", irq_run)):
        with TemporaryDirectory() as tmp:
            result = task(Path(tmp), binary)
            report[group] = result
            print(group, result["samples"], result["coverage"])
    compare("compiler", digest(binary), report["compiler"])
    validate(report)
    print("compiler", report["compiler"])
    if args.verify:
        baseline = json.loads(archive.read_text())
        if baseline["compiler"] != report["compiler"]:
            print("compiler differs from archive", baseline["compiler"])
        for group in ("engine", "batch", "conv", "ram", "irq"):
            if baseline[group] != report[group]:
                raise ValueError(f"{group}: source, input, coverage or first difference changed")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("Batch 8/8, writeback 4/5 (with operands 5/5), RAM known bits 3/3, traps 4/4")


if __name__ == "__main__":
    main()
