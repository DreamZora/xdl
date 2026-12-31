"""Replay R5 swaps and wiring defects against one V1 session and clean processes."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...conv.edits.session import session
from ...stage7d.check_session import request
from ...stage7d.long_session import apply, encode
from ...stage7d.measure import digest, version
from ...stage8b.system import IMAGES
from .. import native
from ..__main__ import ARCHIVE, summary
from ..system import audit
from ..hardware import prepare
from . import diff, fingerprint, rebuild, sources, structure
from .checks import FAULTS, diagnostic, inject, save, stale, verify

ORDER = ("axi-poll", "ahb-poll", "axi-poll", "axi-irq", "ahb-irq", "axi-irq", "axi-poll")
EMIT = ["ir", "map", "v", "sv"]


def project(label):
    bus, profile = label.split("-")
    with TemporaryDirectory(prefix="xumi-r5-build-") as tmp:
        work = Path(tmp)
        case = prepare(work, bus, profile)
        files = {p.name: p.read_text() for p in work.iterdir() if p.is_file()}
    trace = native(case.rows, case.samples) if bus == "axi" else audit(case, case.rows)[0]
    events = summary(trace)
    if events != json.loads(ARCHIVE.read_text())["projects"][profile]["events"]:
        raise ValueError(f"{label}: events, TX or final memory differ from R5.1")
    return case, files, events["ordered_sha256"]


def paired(work, compiler, warm, case, files, expected, fault=None):
    msg = dict(version=1, top=case.args[0], libs=sorted(sources(files).keys()-{case.args[0]}),
               images=IMAGES, engine="interpreter", sim="vectors.jsonl", emit=EMIT)
    with session(work, compiler, errors=bool(fault)) as cold:
        fresh = request(cold, msg)
    cached = request(warm, msg)
    if fault:
        if encode(fresh) != encode(cached):
            raise ValueError(f"{fault}: changed diagnostic or trace before mismatch")
        return diagnostic(cached, files, case.rows, fault)
    for reply, changed in ((fresh, set(case.graph)), (cached, expected)):
        if (reply["ok"] is not True or reply["top"] != "NativeMcu"
                or sorted(reply["rebuilt"]) != sorted(changed)
                or sorted(reply["reused"]) != sorted(case.graph.keys()-changed)
                or reply["plan_reused"] is not (not changed)
                or reply["timing_rebound"] is not bool(changed)):
            raise ValueError(f"expected {sorted(changed)}, got {reply.get('rebuilt')}")
    want = [dict(sample=i, after=a, before=b) for i, (_, a, b) in enumerate(case.rows, 1)]
    want.append(dict(samples=len(case.rows), checked=len(case.rows), engine="interpreter", status="ok"))
    trace = encode(want)
    if encode(cached["trace"]) != trace or encode(fresh["trace"]) != trace:
        raise ValueError("warm or cold observations differ from the full reference")
    outputs = cached["artifacts"]
    if set(outputs) != set(EMIT) or encode(outputs) != encode(fresh["artifacts"]):
        raise ValueError("incomplete or changed warm artifacts")
    return outputs, fingerprint(trace)


def run(work, compiler, warm):
    previous = {}
    last = None
    report = dict(projects={}, steps=[], faults={})
    steps, projects = report["steps"], report["projects"]
    for label in ORDER:
        case, files, events = project(label)
        cmd = [compiler, *case.args]
        changed = rebuild(previous, files, case.graph)
        apply(work, previous, files)
        outputs, trace = paired(work, compiler, warm, case, files, changed)
        current = dict(structure=structure(files, case.graph, outputs),
                       samples=case.samples, images=outputs["map"]["images"],
                       manifest_sha256=fingerprint(files["project.json"]),
                       vectors_sha256=fingerprint(files["vectors.jsonl"]),
                       trace_sha256=trace, events_sha256=events,
                       outputs={k: fingerprint(v if isinstance(v, str) else encode(v))
                                for k, v in outputs.items()})
        restored = label in projects
        if restored:
            if current != projects[label]:
                raise ValueError(f"{label}: different outputs or inputs on return")
        else:
            projects[label] = current
            save(work, label, outputs)
            stale(work, cmd, label, outputs)
        verify(work, cmd, label)
        steps.append(dict(project=label, restored=restored, rebuilt=sorted(changed),
                          reused=len(case.graph)-len(changed)))
        if last is not None:
            bus_change = last.split("-")[0] != label.split("-")[0]
            if bus_change:
                if current["images"] != projects[last]["images"]:
                    raise ValueError("different ROM or RAM during bus transition")
                if label.startswith("ahb-"):
                    delta = diff(previous, files)
                    if delta != report.setdefault("axi_to_ahb", delta):
                        raise ValueError("firmware-dependent bus edit")
            elif sources(previous) != sources(files) or previous["data.hex"] != files["data.hex"]:
                raise ValueError("firmware edit changed hardware or DATA")
            steps[-1]["rejected"] = dict(map="sources" if bus_change else "CODE", rtl=["sv", "v"])
            reason = "sources" if bus_change else 'changed input "CODE"'
            verify(work, cmd, last, error=("E_STALE_MAP", reason))
            for ext in ("sv", "v"):
                verify(work, cmd, label, error=(f"E_STALE_RTL: {ext} ",), stale_rtl=(last, ext))
        if not restored and label.endswith("-irq"):
            faults = report["faults"][label] = {}
            for fault in FAULTS:
                broken = inject(files, fault)
                apply(work, files, broken)
                evidence = paired(work, compiler, warm, case, broken, None, fault)
                apply(work, broken, files)
                # Binding errors preserve the previous plan. A failed simulation
                # has already built the edited design, so undoing it recompiles.
                repair = set() if fault == "width" else rebuild(broken, files, case.graph)
                fixed, replay = paired(work, compiler, warm, case, files, repair)
                if encode(fixed) != encode(outputs) or replay != trace:
                    raise ValueError(f"{label}/{fault}: repair changed outputs")
                faults[fault] = evidence | dict(repair_rebuilt=sorted(repair))
        print(label, "restored" if restored else "built", len(changed), "rebuilt", flush=True)
        previous, last = files, label
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory(prefix="xumi-r5-edits-") as tmp:
        work = Path(tmp)
        with session(work, compiler, errors=True) as warm:
            report = run(work, compiler, warm)
    report["tools"] = dict(xumi=version(compiler, "--version"), xumi_sha256=digest(compiler))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
