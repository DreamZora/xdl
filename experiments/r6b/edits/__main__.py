"""Switch cores and repair rejected edits in a warm V1 process per bus and image."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...r5 import edits as r5_edits
from ...r5.__main__ import summary
from ...r5.edits import fingerprint, rebuild, structure
from ...r5.edits.__main__ import paired, project
from ...r5.edits.checks import save, verify
from ...stage7d.long_session import apply, encode
from ...stage7d.measure import digest, version
from .. import system
from . import BUS, CPU, NEW, OLD, binding_error, broken_binding, core_cost, interface, swap
from .faults import PIPE, directed, mutate, redirect, rejected

CASES = tuple(bus+"-"+profile for bus in BUS for profile in ("poll", "irq"))
BASELINE = Path(r5_edits.__file__).with_name("results.json")


def replacement(label):
    with TemporaryDirectory(prefix="xumi-r6b-build-") as tmp:
        work = Path(tmp)
        case = system.prepare(work, *label.split("-"))
        files = {p.name: p.read_text() for p in work.iterdir() if p.is_file()}
    trace, activity = system.audit(case, case.rows)
    discarded = activity["discarded"]
    if not discarded or any(d["reason"] != "redirect" for d in discarded):
        raise ValueError("these images should exercise redirect but not IRQ cancellation")
    return case, files, summary(trace)["ordered_sha256"]


def record(design, outputs, trace):
    case, files, events = design
    return dict(structure=structure(files, case.graph, outputs),
                samples=case.samples, images=outputs["map"]["images"],
                manifest_sha256=fingerprint(files["project.json"]),
                vectors_sha256=fingerprint(files["vectors.jsonl"]),
                trace_sha256=trace, events_sha256=events,
                outputs={k: fingerprint(v if isinstance(v, str) else encode(v))
                         for k, v in outputs.items()})


def delivery(work, cmd, label, previous, outputs):
    save(work, label, outputs)
    verify(work, cmd, label)
    if previous:
        verify(work, cmd, previous, error=("E_STALE_MAP", "sources"))
        for ext in ("sv", "v"):
            verify(work, cmd, label, error=(f"E_STALE_RTL: {ext} ",), stale_rtl=(previous, ext))
        # Even when current source hashes and RTL bytes are retained, the old
        # definition at the unchanged cpu path must invalidate a mixed map.
        mapping = outputs["map"]
        old_core = OLD if label == "pipe" else NEW
        bad = mapping | {"paths": mapping["paths"] | {CPU: old_core}}
        save(work, "mixed", outputs | {"map": bad})
        verify(work, cmd, "mixed", error=("E_STALE_MAP", "paths"))


def exercise(work, compiler, warm, bus, case, files, normal):
    # The width error leaves the valid design cached. Verify this directly
    # before testing two changes which successfully build different plans.
    if paired(work, compiler, warm, case, files, set()) != normal:
        raise ValueError("static failure poisoned the model or its observations")
    bad = mutate(files, "redirect")
    changed = rebuild(files, bad, case.graph)
    apply(work, files, bad)
    first = redirect(rejected(work, compiler, warm, case, bad), bus, bad, case.rows)
    apply(work, bad, files)
    if paired(work, compiler, warm, case, files, changed) != normal:
        raise ValueError("failed to restore branch redirection")

    # Firmware does not schedule an interrupt on this particular boundary.
    # Verify that the design actually changed, yet the trace remains identical.
    hidden = mutate(files, "irq")
    apply(work, files, hidden)
    outputs, trace = paired(work, compiler, warm, case, hidden, changed)
    structure(hidden, case.graph, outputs)
    if trace != normal[1] or any(outputs[k] == normal[0][k] for k in outputs):
        raise ValueError("expected a nontrivial edit invisible on this particular workload")
    verify(work, [compiler, *case.args], "pipe", error=("E_STALE_MAP", f'changed input "{PIPE}"'))
    apply(work, hidden, files)
    if paired(work, compiler, warm, case, files, changed) != normal:
        raise ValueError("failed to restore interrupt cancellation")
    return dict(redirect=first, repair_rebuilt=sorted(changed), irq_mutant_sha256=fingerprint(hidden[PIPE]),
                irq_sv_sha256=fingerprint(outputs["sv"]))


def run_case(work, compiler, warm, label):
    bus = label.split("-")[0]
    old, new = project(label), replacement(label)
    delta = swap(bus, old[1], new[1], old[0].graph, new[0].graph)
    if old[2] != new[2]:
        raise ValueError(f"{label}: different sequence of useful events")
    result = dict(changes=delta, switches={})
    previous, prior = {}, None
    for name, core, design in (("original", OLD, old), ("pipe", NEW, new), ("restore", OLD, old)):
        case, files, _ = design
        changed = rebuild(previous, files, case.graph)
        step = dict(rebuilt=sorted(changed), reused=len(case.graph)-len(changed))
        if prior:
            # Swap libraries first, while the wrapper still names the removed CPU.
            dangling = broken_binding(files, bus, core, "missing")
            apply(work, previous, dangling)
            error = rejected(work, compiler, warm, case, dangling)
            step["missing"] = binding_error(error, dangling, bus, core, "missing")
            previous = dangling
        apply(work, previous, files)
        outputs, trace = paired(work, compiler, warm, case, files, changed)
        current = record(design, outputs, trace)
        ir = outputs["ir"]["definitions"][core]
        if core == OLD:
            if current != json.loads(BASELINE.read_text())["projects"][label]:
                raise ValueError(f"{name}: different source, firmware, output or trace than R5.4")
            original_signature = interface(ir)
        elif interface(ir) != original_signature:
            raise ValueError("different CPU interface or clock domain")
        delivery(work, [compiler, *case.args], name, prior, outputs)

        broken = broken_binding(files, bus, core, "width")
        apply(work, files, broken)
        error = rejected(work, compiler, warm, case, broken)
        step["width"] = binding_error(error, broken, bus, core, "width")
        apply(work, broken, files)
        if name == "original":
            original_error = error
        elif name == "restore":
            if encode(error) != encode(original_error):
                raise ValueError("restored design lost the original binding diagnostic")
            verify(work, [compiler, *case.args], "original")
            if paired(work, compiler, warm, case, files, set()) != (outputs, trace):
                raise ValueError("repaired old design did not retain its plan")
        else:
            result["mutations"] = exercise(work, compiler, warm, bus, case, files, (outputs, trace))
        if name != "restore":
            result[name] = current | dict(core=core_cost(ir))
        result["switches"][name] = step
        previous, prior = files, name
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    projects = {}
    for label in CASES:
        with TemporaryDirectory(prefix="xumi-r6b-edits-") as tmp:
            work = Path(tmp)
            with session(work, compiler, errors=True) as warm:
                projects[label] = run_case(work, compiler, warm, label)
        print(label, "restored", flush=True)
    case, files, _ = replacement(CASES[0])
    local = directed(compiler, files, case.graph)
    if any(p["mutations"]["irq_mutant_sha256"] != local["mutated_sha256"] for p in projects.values()):
        raise ValueError("different mutation used by local and system probes")
    if args.json:
        tools = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
        report = dict(tools=tools, projects=projects, local=local)
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
