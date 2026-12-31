"""Replay state and transfer contracts using an explicitly supplied Xumi binary."""

import argparse
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from shutil import copytree
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from experiments.axi_lite.replay import simulation
from experiments.baselines.runner import check_fault
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage13 import cases as arbitration
from experiments.stage46a import oracle as streams
from experiments.stage46a.hardware import hardware
from experiments.stage46a.projects import FAULTS as STREAM_FAULTS
from experiments.stage46c.cases import DEFAULTS, plans
from experiments.stage46c.__main__ import FAULTS as CONTROL_FAULTS
from .. import migrate_snapshot
from .traffic import dispatch

HERE = Path(__file__).resolve().parent
CONTROL = HERE.parents[2] / "stage46c"
RENAMES = dict(XModulo="modulo", XBoundedCounter="bounded_counter", XEdges="edges",
               XPulseStretch="pulse_stretch", XStickyBits="sticky_bits",
               XRoundRobin="round_robin", XJoin2="join2", XFork2="fork2")


def cases():
    for case in plans():
        yield case, CONTROL_FAULTS.get(case.key)
    for width in (1, 8, 17):
        case = arbitration.arbiter(width)
        yield case, arbitration.FAULTS[case.name] if width == 8 else None
    for name in ("XJoin2", "XFork2"):
        for i, params in enumerate(streams.PARAMS[name]):
            yield streams.stream(name, params), None if i else STREAM_FAULTS[name]


def design(case, variant):
    if variant == "unit":
        return (HERE.parent / "lib/trial" / (case.name + ".xum")).read_text(), {}
    if case.name == "dispatch":
        if variant in ("direct", "masked"):
            text = (HERE / "direct/dispatch.xum").read_text()
            if variant == "masked":
                text = edit(text, "publish ? cat(cmd, operand) : word",
                            "publish ? (have_cmd & have_arg ? cat(cmd, operand) : 0) : word")
            return text, {}
        w, p = case.params["W"], case.params["P"]
        return (HERE / "dispatch.xum").read_text(), dict(
            winner=f"trial$arb$$round_robin$W${w}",
            pair=f"trial$queues$$join2$A${w+1}$B${p}",
            copies=f"trial$queues$$fork2$W${w+1+p}")
    filename = case.name + ".xum"
    if variant == "direct":
        return (CONTROL / "ref" / filename).read_text(), {}
    caller = edit((CONTROL / filename).read_text(), "import std.control", "import trial.control")
    for old, new in RENAMES.items():
        caller = caller.replace("control." + old, "control." + new)
    timer, detector = ("timer", "detector") if case.name == "SampleMeter" else ("cursor", "stall")
    children = {timer: "modulo$N$" + str(case.params["N"]), detector: "edges",
                "tally": "bounded_counter$LIMIT$" + str(case.params["LIMIT"]),
                "light": "pulse_stretch$LENGTH$" + str(case.params["LENGTH"]),
                "status": "sticky_bits$W$2"}
    return caller, {k: "trial$control$$" + v for k, v in children.items()}


def legacy(text, children):
    text = text.replace("import trial.", "import std.")
    definitions = {}
    for site, definition in children.items():
        name = definition.split("$$")[1].split("$")[0]
        old, = (k for k, v in RENAMES.items() if v == name)
        text = text.replace("." + name, "." + old)
        definitions[site] = definition.replace("trial$", "std$").replace("$$" + name, "$$" + old)
    return text, definitions


def cold(work, cmd, case):
    # Synchronous reset cannot initialize state until the first rising edge.
    pins, post, _ = case.vectors[0]
    events = [dict(inputs=dict(clk=value, **pins)) for value in (0, 1)]
    (work / "cold.jsonl").write_text("".join(json.dumps(row) + "\n" for row in events))
    text = success(invoke(work, cmd, "--events", "cold.jsonl", "--known-bits"))
    first, reset, summary = map(json.loads, text.splitlines())
    require(summary["events"] == 2, "event count")
    known = {}
    for pin, width in case.outputs.items():
        mask = (1 << width) - 1
        # On the first idle event, the arbiter selects A without consulting
        # history. Disabled wrap is also independent of the prior position.
        expected = mask if case.name == "round_robin" or pin == "wrap" else 0
        known[pin] = first["after"][pin]["known"]
        require(known[pin] == expected, f"{case.key} initial {pin} {first}")
        if expected:
            require(first["after"][pin]["value"] == post[pin], f"initial {pin}")
        require(reset["after"][pin] == dict(known=mask, value=post[pin]), f"reset {pin}")
    return known


def exercise(work, engines, case, variant, mutation):
    source, children = design(case, variant)
    if variant == "legacy":
        source, children = legacy(source, children)
    path = case.name + ".xum"
    top = work / path
    top.write_text(source)
    args = [path]
    if variant == "legacy":
        args.extend(("--library-root", "experiments/stdlib"))
    elif children:
        args.extend(("--library-root", "lib"))
    for key, value in case.params.items():
        args.extend(("-P", f"{key}={value}"))
    (work / "vectors.jsonl").write_text(vectors_text(case))
    cmd = [engines["interpreter"], *args]
    graph = {case.name: children, **{child: {} for child in children.values()}}

    def check_map():
        data = success(invoke(work, cmd, "--emit", "netmap"))
        (work / "map.json").write_text(data)
        info = json.loads(data)
        check_hierarchy(info["definitions"], graph)
        for definition in children.values():
            module = definition.split("$$")[1].split("$")[0]
            folder = "lib/trial"
            if variant == "legacy":
                folder = "experiments/stdlib/" + ("trial" if module == "XRoundRobin" else "std")
            require(info["definitions"][definition]["source"] == f"{folder}/{module}.xum",
                    f"wrong source for {definition}")
        return data

    original = check_map()
    report = dict(samples=len(case.vectors))
    if variant == "unit":
        report["before_reset_known"] = cold(work, cmd, case)
    for engine, binary in engines.items():
        simulation(work, [binary, *args], engine, case.vectors)
    report["cost"] = hardware(work, cmd, case, graph, None)
    if mutation:
        old, new, fault = mutation
        top.write_text(edit(source, old, new))
        stale = invoke(work, cmd, "--verify-map", "map.json")
        require(stale.returncode == 1 and "E_STALE_MAP" in stale.stderr, "stale map accepted")
        check_map()
        for engine, binary in engines.items():
            mutated = [binary, *args]
            check_fault(invoke(work, mutated, "--sim", "vectors.jsonl", "--engine", engine), mutated, case, fault)
        hardware(work, cmd, case, graph, fault)
        report["first_difference"] = fault
        top.write_text(source)
        require(check_map() == original, "map not restored")
        simulation(work, cmd, "interpreter", case.vectors)
    return report


def migration(work, engines, results):
    old = subprocess.check_output(["git", "archive", "728c782b", "experiments/stdlib"], cwd=HERE.parents[3])
    with tarfile.open(fileobj=BytesIO(old)) as archive:
        archive.extractall(work, filter="data")
    migrate_snapshot(work / "experiments/stdlib")
    for name in RENAMES.values():
        path = f"lib/trial/{name}.xum"
        cmd = [engines["interpreter"], path]
        params = json.loads(success(invoke(work, cmd, "--emit", "signature")))["parameters"]
        for param in params:
            bad = invoke(work, cmd, "-P", param + "=0", "--emit", "signature")
            require(bad.returncode == 1 and f"E_PARAM: expected positive {param}" in bad.stderr,
                    f"zero {name}.{param} accepted")
    projects = [case for case in plans() if case.name in DEFAULTS]
    projects.extend(dispatch(w, p)[0] for w, p in SIZES)
    for case in projects:
        before = exercise(work, engines, case, "legacy", None)
        results[case.key + ".legacy"] = before
        require(before["cost"] == results[case.key + ".library"]["cost"], f"{case.key} migration")
        if case.name == "dispatch":
            masked = exercise(work, engines, case, "masked", None)
            results[case.key + ".masked"] = masked
            direct = results[case.key + ".direct"]["cost"]
            for fmt, cost in masked["cost"].items():
                added = cost["combinational"] - direct[fmt]["combinational"]
                require(added == case.outputs["data_unit"], f"{case.key} {fmt} masking")


SIZES = ((1, 1), (8, 5), (13, 9))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, required=True)
    args = parser.parse_args()
    engines = dict(interpreter=args.compiler.resolve(strict=True), orc=args.orc.resolve(strict=True))
    results = {}
    with TemporaryDirectory(prefix="xumi-state-") as tmp:
        work = Path(tmp)
        copytree(HERE.parent / "lib", work / "lib")
        for case, mutation in cases():
            if case.name in DEFAULTS:
                for variant in ("direct", "library"):
                    results[case.key + "." + variant] = exercise(work, engines, case, variant, None)
            else:
                case = replace(case, name=RENAMES[case.name])
                results[case.key] = exercise(work, engines, case, "unit", mutation)
        for width, arg_width in SIZES:
            case, counts = dispatch(width, arg_width)
            for variant in ("direct", "library"):
                run = exercise(work, engines, case, variant, None)
                results[case.key + "." + variant] = dict(run, transactions=counts)
        migration(work, engines, results)
    print(json.dumps(results, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
