"""Check the same nonuniform routing trace against real Xumi and both netlist stages."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import hardware, interface, mapping, project
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _unique_object, vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.simulation.trace import compare, stimuli
from . import DESIGN, FAULTS, GRAPH, TARGETS, Fabric
from .oracle import rows, audit, masked

SPEC = SimpleNamespace(SOURCES=tuple(DESIGN/f"{name}.xdl" for name in GRAPH), GRAPH=GRAPH,
                       INPUTS=Fabric.ports[0], OUTPUTS=Fabric.ports[1])


def bits(fault):
    if fault:
        cycle, phase, pin, want, got = fault
        width = SPEC.OUTPUTS[pin]
        return cycle, phase, pin, f"{want:0{width}b}", f"{got:0{width}b}"


def check_orc(work, command, case, fault):
    (work/"vectors.jsonl").write_text(vectors_text(case, checks=False))
    lines = success(invoke(work, command, "--sim", "vectors.jsonl", "--engine", "orc")).splitlines()
    n = len(case.vectors)
    _check(lines.pop(), dict(samples=n, engine="orc", checked=0, status="ok"), "completion")
    first = None
    for i, (line, (_, after, before)) in enumerate(zip(lines, case.vectors, strict=True), 1):
        data = json.loads(line, object_pairs_hook=_unique_object)
        if data["sample"] != i or i == 1 and data["before"] is not None:
            raise ValueError("invalid sample sequence")
        for phase, expected in (("before", before), ("after", after)):
            if i == 1 and phase == "before":
                continue
            for pin in case.outputs:
                actual = data[phase][pin]
                if type(actual) is not int or not 0 <= actual < (1 << case.outputs[pin]):
                    raise ValueError(f"ORC invalid {pin} at {i} {phase}")
                if first is None and actual != expected[pin]:
                    first = i, phase, pin, expected[pin], actual
    if first != fault:
        raise ValueError(f"ORC first difference {first}, expected {fault}")


def verify(work, compiler, orc, quick, case, vector, key):
    cmd = project(work, compiler, SPEC)
    fault = None
    record = {}
    if key in FAULTS:
        module, old, new, fault = FAULTS[key]
        path = work/f"{module}.xdl"
        text = path.read_text()
        path.write_text(edit(text, old, new))
        record.update(file=path.name, line=text[:text.index(old)].count("\n")+1, first=list(fault))
    record["sources"] = {p.name: digest(work/p.name) for p in SPEC.SOURCES}
    raw = success(invoke(work, cmd, "--events", "events.jsonl", "--known-bits"))
    first = compare(vector, SPEC.OUTPUTS, raw)
    if first != bits(fault):
        raise ValueError(f"{key} interpreter first difference {first}, expected {bits(fault)}")
    if not fault:
        # Apply the transaction ledger directly to the observed DUT pins.
        events = [json.loads(x)["after"] for x in raw.splitlines()[:-1]]
        pins = [{k: w["value"] for k, w in sample.items()} for sample in events]
        actual = [dict(inputs=row["inputs"], before=pins[2*i] if i else None, after=pins[2*i+1])
                  for i, row in enumerate(vector)]
        record["observed"] = audit(actual)
    if orc:
        check_orc(work, [orc, *cmd[1:]], case, fault)
    if not quick:
        outputs = {t: success(invoke(work, cmd, "--emit", t)) for t in TARGETS}
        if not fault:
            loc = mapping(work, cmd, SPEC, outputs)
            if (loc["children"], loc["registers"], loc["state_bits"]) != (6, 14, 80):
                raise ValueError(f"unexpected state inventory {loc}")
            record["mapping"] = loc
        record["hardware"] = {}
        for target, code in outputs.items():
            try:
                record["hardware"][target] = hardware(work, SPEC, case, target, code, fault, 80)
            except Exception as exc:
                raise RuntimeError(f"{key}/{target}: {exc}") from exc
    return record


def rejections(work, compiler):
    """Compile failures are distinct from the five functioning but incorrect circuits."""
    messages = {}
    for file, old, new, code, location, marker in (
        ("Merge.xdl", "let space = !full | ready", "let space = !rst & (!full | ready)",
         "E_RESET", "13:22", "Fabric.pair"),
        ("Fabric.xdl", "ready = core.take_left", "ready = pair.take_left",
         "E_COMB_LOOP", "12:26", "Fabric.pair.space (Merge.xdl:13:13)"),
    ):
        cmd = project(work, compiler, SPEC)
        path = work/file
        path.write_text(edit(path.read_text(), old, new))
        for kind in ("ir", *TARGETS):
            p = invoke(work, cmd, "--emit", kind)
            if (p.returncode != 1 or p.stdout or not p.stderr.startswith(f"{file}:{location}: {code}:")
                    or marker not in p.stderr or messages.setdefault(code, p.stderr.strip()) != p.stderr.strip()):
                raise ValueError(f"{kind}: wrong {code} rejection {p.stderr}")
    return messages


def run(compiler, quick, orc):
    trace = rows()
    vector = masked(trace)
    case = interface(SPEC, [(r["inputs"], r["after"], r["before"] or dict.fromkeys(SPEC.OUTPUTS, 0))
                            for r in trace])
    report = dict(coverage=audit(trace), compiler=digest(compiler), orc=digest(orc) if orc else None,
                  trace=sha256(json.dumps(trace, sort_keys=True).encode()).hexdigest(), cases={})
    if not quick:
        report["tools"] = {tool: version(tool, "-V") for tool in ("yosys", "iverilog", "vvp")}
    with TemporaryDirectory(prefix="xumi-noc-") as tmp:
        work = Path(tmp)
        report["rejections"] = rejections(work, compiler)
        (work/"events.jsonl").write_text(stimuli(trace))
        for name in ("base", *FAULTS):
            report["cases"][name] = verify(work, compiler, orc, quick, case, vector, name)
    if report["coverage"] != report["cases"]["base"]["observed"]:
        raise ValueError("different accepted or delivered transactions")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--json", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    report = run(args.compiler.resolve(strict=True), args.quick, args.orc.resolve(strict=True) if args.orc else None)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        archive = json.loads(Path(__file__).with_name("results.json").read_text())
        archive.update(compiler=report["compiler"], orc=report["orc"])
        if args.quick:
            archive.pop("tools")
            for case in archive["cases"].values():
                case.pop("hardware")
                case.pop("mapping", None)
        if archive != json.loads(json.dumps(report)):
            cli.error("network results differ from archived run")
    print("NoC", report["coverage"], "ORC", bool(args.orc), "hardware replays", 0 if args.quick else 48)


if __name__ == "__main__":
    main()
