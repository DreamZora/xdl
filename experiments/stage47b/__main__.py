"""Replay explicit Xumi, checked record bindings, negative cases and generated codecs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from ..axi_lite.replay import simulation
from ..baselines.runner import check_fault, project
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke
from ..stage7d.measure import digest, version
from ..stage8b.simulation.runner import events
from ..stage12d.layouts import run, synthesize, vectors
from ..stage12d.__main__ import command, migrate
from ..stage21.__main__ import cross, signature
from ..stage21.artifacts import FORMATS, emit
from ..stage21.cases import FIRST, case, intent, tx
from ..stage21.emit import template
from ..stage21.groups import render
from ..video import PORTS, SOURCES, oracle
from .hardware import hardware

ROOT = Path("experiments/stage47b")
CATALOG = ROOT / "records.json"
TOOL = [sys.executable, "-m", "xumi_tools.records"]
WORDS = {
    "Pixel": dict(strength=8, axis_0_pos=3, axis_1_pos=3, last=1),
    "Flags": dict(valid=1, code=1),
    "One": dict(code=1),
    "Accept": dict(ready=1),
}


def codecs(work, compiler, synth):
    summary = {}
    for name, fields in WORDS.items():
        path = work / (name + ".xum")
        path.write_text(run([*TOOL, "codec", CATALOG, name]).stdout)
        rows = list(vectors(fields))
        raw = "".join(json.dumps(row) + "\n" for row in rows)
        lines = run([compiler, path, "--sim", "-"], input=raw).stdout.splitlines()
        count = len(rows)
        if len(lines) != count + 1 or json.loads(lines[-1]) != dict(
                status="ok", samples=count, checked=count, engine="interpreter"):
            raise ValueError(f"incomplete codec {name}")
        summary[name] = dict(samples=count, sha256=digest(path),
                             zero_cells=synthesize(work, compiler, name, fields) if synth else None)
    return summary


def video(work, compiler):
    work.mkdir()
    for filename in SOURCES:
        (work / Path(filename).name).write_bytes(Path(filename).read_bytes())
    top = work / "VideoEdge.xum"
    cmd = command(compiler, top)
    rows = oracle.suite()[0]
    baseline = events(work, cmd, rows, PORTS[1])
    source = migrate(top.read_text())
    for prefix in ("value_", "read_"):
        for index, field in enumerate("xy"):
            source = edit(source, prefix + field, f"{prefix}axis_{index}_pos")
    top.write_text(source)
    if baseline != events(work, [*cmd, "--lib", work.parent / "Pixel.xum"], rows, PORTS[1]):
        raise ValueError("nested coordinates changed the stream")
    return dict(samples=len(rows), events=2 * len(rows), source=digest(top),
                trace=sha256(baseline.encode()).hexdigest())


def crossed(top, plan):
    if top == "AxiLoop":
        plan["views"]["Bridge"]["pins"].update({"aw.addr": "wdata", "wdata": "awaddr"})
        return "device.awaddr"
    if top == "RoundRobinTx":
        plan["links"][0][0], plan["links"][1][0] = "b.Queue", "a.Queue"
        return "grant.valid_a"
    if top == "Mac2":
        plan["views"]["Send"]["pins"]["activation"] = "weight"
        return "second.act"
    raise ValueError(top)


def faults(work, cmd, fixture, params, plan, source, template_path):
    top = fixture.name
    path = work / cmd[1]
    bad = work / "bad.json"

    def reject(action, marker, declaration=CATALOG, binding=plan):
        target = template_path if action == "connect" else path
        result = run([*TOOL, action, declaration, binding, target, *params], status=1)
        detail = result.stderr.strip().replace(str(work) + "/", "")
        if result.stdout or not detail.startswith("E_RECORD:") or marker not in detail:
            raise ValueError(f"expected {marker} without output, got {detail}")
        return detail

    spec = json.loads(plan.read_text())
    marker = crossed(top, spec)
    bad.write_text(json.dumps(spec))
    report = dict(plan=reject("connect", marker, binding=bad))
    # Independently create the same fault with the older, unchecked emitter.
    path.write_text(render(template(top), cross(top)))
    report["source"] = reject("check", marker)
    report["first"] = FIRST[top][1]
    check_fault(invoke(work, cmd, "--sim", "vectors.jsonl"), cmd, fixture, report["first"])
    path.write_text(source)
    if top == "RoundRobinTx":
        catalog = json.loads(CATALOG.read_text())
        catalog["records"]["Offer"]["fields"][0][2] = "uint[1]"
        bad.write_text(json.dumps(catalog))
        report["kind"] = reject("check", "expected data uint[1], got data bit", declaration=bad)
        for key, value, reason in (
            ("definition", "Fifo2$W$7", "expected Fifo2$W$7"),
            ("pins", dict(valid="valid_in", data="data_out", ready="ready_out"), "missing output"),
        ):
            spec = json.loads(plan.read_text())
            spec["views"]["Queue"][key] = value
            bad.write_text(json.dumps(spec))
            report[key] = reject("check", reason, binding=bad)
        spec = json.loads(plan.read_text())
        spec["views"]["Queue"]["pins"]["ready"] = "rst"
        bad.write_text(json.dumps(spec))
        report["control"] = reject("check", "expected data bit, got reset", binding=bad)
        contract = json.loads(Path(params[1]).read_text())
        del contract["checks"]["RoundRobinTx.grant.valid_a"]
        bad.write_text(json.dumps(contract))
        params[1] = bad
        report["omitted"] = reject("connect", "missing independent check")
    return report


def evaluate(work, compiler, jit, top, synth, jobs):
    spec, fixture, bits = case(top)
    cmd = project(work, compiler, spec)
    path = work / cmd[1]
    contract, plan = ROOT / (top + ".intent.json"), ROOT / (top + ".json")
    template_path = Path("experiments/stage21/templates") / (top + ".xum.in")
    if json.loads(contract.read_text()) != intent(top):
        raise ValueError("independent wiring contract changed")
    params = ["--intent", contract, "--compiler", compiler]
    for lib in spec.SOURCES[1:]:
        params.extend(("--lib", work / lib.name))

    def check():
        return json.loads(run([*TOOL, "check", CATALOG, plan, path, *params]).stdout)

    def replay():
        interp = simulation(work, cmd, "interpreter", fixture.vectors)
        if interp != simulation(work, [jit, *cmd[1:]], "orc", fixture.vectors):
            raise ValueError(f"{top} engine discrepancy")
        return interp

    (work / "vectors.jsonl").write_text(vectors_text(fixture))
    explicit = check()
    baseline, _ = signature(work, cmd, spec, bits, None)
    reference = replay()
    outputs = {fmt: emit(work, cmd, fmt) for fmt in FORMATS}
    text = run([*TOOL, "connect", CATALOG, plan, template_path, *params]).stdout
    path.write_text(text)
    checked = check()
    if explicit["members"] != checked["members"] or not all("expression" in checked["checked"][target]
                                                          for target in intent(top)["checks"]):
        raise ValueError(f"{top} missing pin origins")
    if signature(work, cmd, spec, bits, None)[0] != baseline or replay() != reference:
        raise ValueError(f"{top} changed IR or behavior")
    report = dict(samples=len(reference), register_bits=bits, links=len(checked["links"]),
                  members=len(checked["members"]), generated=digest(path), intent=digest(contract),
                  sources={p.name: digest(p) for p in spec.SOURCES}, plan=digest(plan),
                  template=digest(template_path), vectors=digest(work / "vectors.jsonl"),
                  faults=faults(work, cmd, fixture, params.copy(), plan, text, template_path), outputs={})
    if check() != checked:
        raise ValueError(f"{top} failed to restore source")
    if top == "RoundRobinTx":
        audit = tx.score((i, before, after) for i, after, before in reference)
        for key in ("completed", "dropped", "accepted"):
            audit[key] = list(map(len, audit[key]))
        report["audit"] = audit
    for fmt, old in outputs.items():
        current = emit(work, cmd, fmt)
        if current != old:
            raise ValueError(f"{top} changed {fmt}")
        report["outputs"][fmt] = dict(sha256=sha256(current.encode()).hexdigest())
    if synth:
        with ThreadPoolExecutor(max_workers=jobs) as workers:
            tasks = {fmt: workers.submit(hardware, work / fmt, spec, fixture, fmt, text, bits)
                     for fmt, text in outputs.items()}
            report["outputs"] = {fmt: task.result() for fmt, task in tasks.items()}
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--hardware", action="store_true")
    cli.add_argument("--jobs", type=int, default=2)
    args = cli.parse_args()
    compiler, jit = args.compiler.resolve(strict=True), args.orc.resolve(strict=True)
    report = dict(compiler=digest(compiler), orc=digest(jit), hardware=args.hardware,
                  catalog=digest(CATALOG), projects={})
    if args.hardware:
        report["tools"] = {tool: version(tool, "-V") for tool in ("yosys", "iverilog", "vvp")}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report["codecs"] = codecs(work, compiler, args.hardware)
        report["video"] = video(work / "video", compiler)
    for top in ("AxiLoop", "RoundRobinTx", "Mac2"):
        with TemporaryDirectory() as tmp:
            report["projects"][top] = evaluate(Path(tmp), compiler, jit, top, args.hardware, args.jobs)
    if report["compiler"] != digest(compiler) or report["orc"] != digest(jit):
        raise ValueError("compiler changed during replay")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
