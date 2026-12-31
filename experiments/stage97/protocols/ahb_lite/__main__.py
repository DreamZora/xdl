"""Run the two clients against the frozen, current and restored AHB-Lite library."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.baselines.runner import FORMATS, check_fault, hardware, interface
from experiments.axi_lite.replay import simulation
from experiments.r5 import targets
from experiments.r5.targets.__main__ import coverage
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import invoke, success
from experiments.stage7d.measure import version
from experiments.stage13.hardware import logic
from experiments.syntax.verify_rtl import ROOT
from .oracle import DUAL, SENSOR, SENSOR_FIRST, sensor_rows

HERE = Path(__file__).resolve().parent
PACKED_LIB = "c3cff599"
BUS = "io$ahb_lite$$single_target$T$1$D$2"
SOURCE = "io/single_target.xum"


def setup(work):
    shutil.copytree(HERE / "lib", work / "current")
    for entry in ("io/ahb_lite.xum", SOURCE):
        path = HERE.relative_to(ROOT) / "lib" / entry
        original = subprocess.check_output(["git", "show", f"{PACKED_LIB}:{path.with_suffix('.xdl')}"], cwd=ROOT)
        destination = work / "packed" / entry
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(original.replace(b'.xdl"', b'.xum"'))
    for path in (*HERE.glob("*.xum"), *(ROOT / "examples/ahb").glob("*.xum")):
        shutil.copy(path, work)


def run_design(work, cmd, case, graph, state_bits, fault=None):
    if fault:
        result = invoke(work, cmd, "--sim", "vectors.jsonl")
        location = check_fault(result, cmd, case, fault)
    else:
        simulation(work, cmd, "interpreter", case.vectors)

    outputs = {}
    cost = {}
    for fmt in FORMATS:
        design = success(invoke(work, cmd, "--emit", fmt))
        hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, design, fault, state_bits)
        outputs[fmt] = design
        module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
        cost[fmt] = logic(module)
    if fault:
        return dict(first=fault, observed_at=[cmd[1], *location])
    return cost, outputs


def mutations(case):
    module = "current/" + SOURCE
    if case.name == "dual":
        edits = {
            "new_target": ("dual.xum", "let selected = target ?", "let selected = bit_at(haddr, 10) ?"),
            "advance_wait": (module, "let take = ready", "let take = (ready | stalled)"),
            "short_error": (module, "let ready = !stalled & !first", "let ready = !stalled"),
            "commit_error": (module, "drive write_fire = finish & writing & !denied",
                             "drive write_fire = finish & writing"),
            "widen_byte": (module, "let word = hsize == 2", "let word = (hsize == 2) | byte_access"),
        }
        for name, change in edits.items():
            yield name, [change], targets.FIRST[name]
    else:
        yield "consume_wait", [
            ("sampler.xum", "let pop = bus.read_fire", "let pop = (bus.read_fire | !bus.hready)"),
        ], SENSOR_FIRST["consume_wait"]
        yield "require_local_ready", [
            ("capture_loop.xum", "inst device = sampler(", "inst device = sampler(local_ready = rsp_ready,"),
            ("sampler.xum", "module sampler(", "module sampler(in local_ready: bit,"),
            ("sampler.xum", "let pop = bus.read_fire", "let pop = local_ready & bus.read_fire"),
        ], SENSOR_FIRST["require_local_ready"]


def run_client(work, compiler, case, libs, graph, bits):
    command = [compiler, case.name + ".xum"]
    for name in libs:
        command.extend(["--lib", name])
    (work / "vectors.jsonl").write_text(vectors_text(case))
    missing = invoke(work, command, "--emit", "ir")
    if missing.returncode != 1 or missing.stdout or "E_IMPORT: unbound library io.ahb_lite" not in missing.stderr:
        raise ValueError(f"expected an unbound dependency: {missing.stderr}")
    results = dict(missing=missing.stderr.strip(), edges=len(case.vectors), faults={})
    first = None
    for revision, library in (("current", "current"), ("packed", "packed"), ("restore", "current")):
        cmd = [*command, "--library-root", library]
        sources = json.loads(success(invoke(work, cmd, "--emit", "sources")))
        members = {p["path"] for p in sources["files"] if p["library"] == "ahb_lite"}
        expected = {library + "/io/ahb_lite.xum", library + "/" + SOURCE}
        if members != expected or [b["key"] for b in sources["bindings"]] != ["io.ahb_lite"]:
            raise ValueError(sources)
        cost, outputs = run_design(work, cmd, case, graph, bits - int(library == "packed"))
        if revision == "current":
            first = outputs
        elif (outputs == first) != (revision == "restore"):
            raise ValueError(f"{case.name}: stale or misbound outputs on {revision}")
        results[revision] = dict(files=sorted(members), cost=cost)
    for name, changes, fault in mutations(case):
        originals = {}
        for file, old, new in changes:
            path = work / file
            previous = path.read_text()
            originals.setdefault(path, previous)
            path.write_text(edit(previous, old, new))
        report = run_design(work, [*command, "--library-root", "current"], case, graph, bits, fault)
        results["faults"][name] = dict(**report, edits=[dict(file=f, old=a, new=b) for f, a, b in changes])
        for path, content in originals.items():
            path.write_text(content)
    return results


def run():
    compiler = (ROOT / "target/release/xumi").resolve(strict=True)
    versions = dict(xumi=version(compiler, "--version"), yosys=version("yosys", "-V"),
                    iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        setup(work)
        rows = list(targets.rows())
        case = interface(targets, rows)
        (work / "vectors.jsonl").write_text(vectors_text(case))
        original, _ = run_design(work, [compiler, "AhbPair.xum", "--lib", "AhbWord.xum"],
                                 case, targets.GRAPH, 91)
        dual = run_client(work, compiler, interface(DUAL, rows), ["AhbWord.xum"],
                          {"dual": dict(bus=BUS, left="AhbWord", right="AhbWord"),
                           BUS: {}, "AhbWord": {}}, 91)
        dual.update(coverage=coverage(), original=original)
        rows = list(sensor_rows())
        short = vectors_text(interface(SENSOR, rows[:13]))
        if short != (HERE / "short.jsonl").read_text():
            raise ValueError("short.jsonl no longer matches the sensor collision")
        sensor = run_client(work, compiler, interface(SENSOR, rows), ["AhbBridge.xum", "sampler.xum"],
                            {"capture_loop": dict(host="AhbBridge", device="sampler"),
                             "AhbBridge": {}, "sampler": dict(bus=BUS), BUS: {}}, 123)
        active = [(p, post, pre) for p, post, pre in rows[1:] if not p["rst"]]
        sensor.update(coverage=dict(
            accepted=sum(p["req_valid"] and pre["req_ready"] for p, _, pre in active),
            delivered=sum(pre["rsp_valid"] and p["rsp_ready"] for p, _, pre in active),
            error_last=sum(pre["hresp"] and pre["hready"] for _, _, pre in active),
            waits=sum(not pre["hready"] and not pre["hresp"] for _, _, pre in active),
            backpressure=sum(pre["rsp_valid"] and not p["rsp_ready"] for p, _, pre in active),
            consumptions=[n for n, (_, post, pre) in enumerate(rows, 1) if post["consumed"] > pre["consumed"]],
            resets=[n for n, (p, _, _) in enumerate(rows, 1) if p["rst"]]))
    return dict(tools=versions, packed_revision=PACKED_LIB, dual=dual, capture_loop=sensor)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
