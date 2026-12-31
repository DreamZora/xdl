"""Check logical imports, old/new values, and raw and flattened logic for each output."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.legacy_release import source as v1_source
from ..baselines.runner import FORMATS, check_fault, hardware
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.edits import finish, launch
from ..stage7d.measure import digest, version
from ..stage13.hardware import logic
from ..stage22.project import definition, refusal
from .cases import DEFAULTS, plans

LIB = Path("stdlib/std")
HERE = Path("experiments/stage46c")
DECL = LIB / "control.xum"
IMPORT = ["--library", f"std.control={DECL}"]
COMPONENTS = ["XModulo", "XBoundedCounter", "XEdges", "XPulseStretch", "XStickyBits"]
FILES = [DECL, *(LIB / (name + ".xum") for name in COMPONENTS)]
FAULTS = {
    "XModulo_N3": ("!clear & enable & last", "enable & last", (36, "before", "wrap", 0, 1)),
    "XBoundedCounter_LIMIT5": ("!down & !at_max", "!down & (count != 2)",
                               (52, "after", "value", 3, 2)),
    "XEdges": ("enable & level & !previous", "level & !previous", (8, "after", "rise", 0, 1)),
    "XPulseStretch_LENGTH3": ("cancel ? 0 : trigger ? LENGTH", "trigger ? LENGTH : cancel ? 0",
                              (21, "after", "active", 0, 1)),
    "XStickyBits_W3": ("set_bits | (held & (clear_bits ^ ones))", "(set_bits | held) & (clear_bits ^ ones)",
                       (30, "after", "pending", 1, 0)),
}


def source(case, variant):
    folder = {"library": HERE, "explicit": HERE / "ref"}.get(variant, LIB)
    return folder / (case.name + ".xum")


def graph(case, variant):
    if variant != "library":
        return {case.name: {}}
    n, limit, length = (case.params[k] for k in ("N", "LIMIT", "LENGTH"))
    cursor, edge = (("timer", "detector") if case.name == "SampleMeter" else ("cursor", "stall"))
    children = {cursor: definition("control", "XModulo", N=n),
                edge: definition("control", "XEdges"),
                "tally": definition("control", "XBoundedCounter", LIMIT=limit),
                "light": definition("control", "XPulseStretch", LENGTH=length),
                "status": definition("control", "XStickyBits", W=2)}
    return {case.name: children, **{value: {} for value in children.values()}}


def audit(work, cmd, case, variant):
    sig = json.loads(success(invoke(work, cmd, "--emit", "signature")))
    numeric = {"phase", "addr", "index", "value", "backlog", "groups", "pending", "clear_bits",
               "set_bits", "ack", "flags"}
    for side in ("inputs", "outputs"):
        ports = {key: (item["width"], item["type"]) for key, item in sig[side].items()}
        expected = {key: (w, f"uint[{w}]" if key in numeric else "clock" if key == "clk" else "bit")
                    for key, w in getattr(case, side).items()}
        require(ports == expected, f"{case.key} {side} {ports}")
    domain = sig["domains"]["default"]
    require(set(sig["domains"]) == {"default"} and domain["clock"] == "clk" and domain["edge"] == "rising"
            and domain["reset"] == dict(signal="rst", active_high=True, mode="sync",
                                        priority="before_update", release_stages=0), "clock contract")
    data = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    modules = graph(case, variant)
    check_hierarchy(data["definitions"], modules)
    paths = {case.name: case.name, **{f"{case.name}.{k}": v for k, v in modules[case.name].items()}}
    files = [source(case, variant)] + (FILES if variant == "library" else [])
    expected = {str(p): digest(work / p) for p in files}
    require(data["paths"] == paths and data["sources"] == expected, f"{case.key} stale paths")
    top = data["definitions"][case.name]
    require(top["parameters"] == case.params, f"{case.key} parameters")
    for site, kind in modules[case.name].items():
        instance = top["instances"][site]
        module = data["definitions"][kind]
        name = kind.split("$$")[1].split("$")[0]
        path = LIB / (name + ".xum")
        require(module["source"] == str(path) and
                token((work / path).read_bytes().splitlines(), module["at"]).decode() == name,
                f"{kind} declaration")
        require(token((work / cmd[1]).read_bytes().splitlines(), instance["source"]).decode() == site,
                f"{kind} call")
        for pin in ("clk", "rst"):
            require(instance["pins"][pin]["references"] == [pin], f"{site} wrong {pin}")
    return data["outputs"]


def boundaries(work, binary):
    errors = {}
    for name, param in zip(COMPONENTS, ("N", "LIMIT", None, "LENGTH", "W"), strict=True):
        if param:
            cmd = [binary, str(LIB / (name + ".xum")), "-P", param + "=0"]
            errors[name] = refusal(work, cmd, "E_PARAM", f"expected positive {param}")
    for name in DEFAULTS:
        base = [binary, str(HERE / (name + ".xum"))]
        errors[name] = refusal(work, base, "E_IMPORT", "std.control")
        cmd = [*base, *IMPORT]
        declaration = (work / DECL).read_text()
        (work / DECL).write_text(edit(declaration, '    export XModulo from "XModulo.xum"\n', ''))
        errors[name + "_visibility"] = refusal(work, cmd, "E_VISIBILITY", "does not export XModulo")
        (work / DECL).write_text(declaration)
        inventory = json.loads(success(invoke(work, cmd, "--emit", "sources")))
        binding, = inventory["bindings"]
        require(binding["key"] == "std.control" and binding["library"] == "Control"
                and binding["local"] == "control" and binding["path"] == str(DECL), "import")
        public = {f["name"] for f in inventory["files"] if f.get("key") == "std.control"
                  and f["kind"] == "module" and f["public"]}
        require(public == set(COMPONENTS), "export inventory")
        netmap = success(invoke(work, cmd, "--emit", "netmap"))
        (work / "old.json").write_text(netmap)
        path = work / LIB / "XEdges.xum"
        text = path.read_text()
        path.write_text("// moved\n" + text)
        errors[name + "_stale"] = refusal(work, [*cmd, "--verify-map", "old.json"],
                                           "E_STALE_MAP", path.name)
        path.write_text(text)
        require(netmap == success(invoke(work, cmd, "--emit", "netmap")), "map recovery")
    return errors


def simulate(work, cmd, case, engine, fault):
    result = invoke(work, cmd, "--sim", "vectors.jsonl", "--engine", engine, "--batch-size", "7")
    if fault:
        check_fault(result, cmd, case, fault)
        return "detected"
    count = len(case.vectors)
    lines = success(result).splitlines()
    require(len(lines) == count + 1, f"{case.key} sample count")
    _samples(case, lines[:-1])
    _check(lines[-1], dict(engine=engine, samples=count, checked=count, status="ok"), "summary")
    return "passed"


def trial(work, binary, orc, quick, case, variant):
    path = source(case, variant)
    cmd = [binary, str(path)]
    if variant == "library":
        cmd.extend(IMPORT)
    if tuple(case.params.values()) != DEFAULTS.get(case.name):
        for key, value in case.params.items():
            cmd.extend(["-P", f"{key}={value}"])
    fault = None
    if variant == "fault":
        old, new, fault = FAULTS[case.key]
        (work / path).write_text(edit(v1_source(path).read_text(), old, new))
    outputs = audit(work, cmd, case, variant)
    results = {}
    for engine, executable in (("interpreter", binary), ("orc", orc)):
        results[engine] = (simulate(work, [executable, *cmd[1:]], case, engine, fault)
                           if executable else "not_run")
    if fault:
        results["first_difference"] = fault
    results["hardware"] = {}
    if not quick:
        for target in FORMATS:
            text = success(invoke(work, cmd, "--emit", target))
            require(sha256(text.encode()).hexdigest() == outputs[target]["sha256"], f"stale {target}")
            hardware(work, SimpleNamespace(GRAPH=graph(case, variant)), case, target, text,
                     fault, case.state_bits)
            mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            cost = logic(mapped)
            if not fault:
                folded = int(case.params.get("N") == 1)
                require(cost["flops"] == case.state_bits - folded,
                        f"{case.key} {variant} {target} unexpected state bits {cost}")
            results["hardware"][target] = "detected" if fault else cost
    if fault:
        (work / path).write_bytes(v1_source(path).read_bytes())
        simulate(work, cmd, case, "interpreter", None)
    return results


def files():
    return FILES + [folder / (name + ".xum") for folder in (HERE, HERE / "ref") for name in DEFAULTS]


def variants(case):
    if case.name in DEFAULTS:
        return ("explicit", "library")
    return ("unit", "fault") if case.key in FAULTS else ("unit",)


def session(work, binary, case):
    """Edit one imported definition and keep the other four child definitions warm."""
    top = str(source(case, "library"))
    request = dict(version=1, top=top, libraries={"std.control": str(DECL)},
                   sim="vectors.jsonl", emit=[*FORMATS, "netmap"])
    leaf = LIB / "XEdges.xum"
    original = (work / leaf).read_text()
    swapped = edit(original, "enable & level & !previous", "enable & !previous & level")
    broken = edit(swapped, "drive rise = rose", "drive rise = missing_event")
    modules = graph(case, "library")
    edge = definition("control", "XEdges")
    site, = [k for k, v in modules[case.name].items() if v == edge]
    changed = {case.name, edge}
    steps = [(original, set(modules)), (original, set()), (swapped, changed),
             (broken, None), (swapped, set()), (original, changed)]
    history = []
    warm = launch(work, [binary, "--session-v1"])
    try:
        for text, rebuilt in steps:
            (work / leaf).write_text(text)
            warm.stdin.write((json.dumps(request) + "\n").encode())
            warm.stdin.flush()
            reply = json.loads(warm.stdout.readline())
            if rebuilt is None:
                diag = reply["diagnostic"]
                require(not reply["ok"] and diag["code"] == "E_NAME" and
                        diag["instance"] == f"{case.name}.{site}" and diag["primary"]["file"] == str(leaf)
                        and diag["secondary"]["file"] == top, f"{case.key} diagnostic {diag}")
                history.append(dict(error=diag["code"], instance=diag["instance"]))
                continue
            require(reply["ok"] and set(reply["rebuilt"]) == rebuilt and
                    set(reply["reused"]) == set(modules) - rebuilt and
                    reply["plan_reused"] == (not rebuilt), f"{case.key} stale rebuild")
            for fmt in request["emit"]:
                cold = success(invoke(work, [binary, top, *IMPORT], "--emit", fmt))
                expected = json.loads(cold) if fmt == "netmap" else cold
                require(reply["artifacts"][fmt] == expected, f"{case.key} stale {fmt}")
            lines = [json.dumps(row) for row in reply["trace"]]
            count = len(case.vectors)
            require(len(lines) == count + 1, "warm trace length")
            _samples(case, lines[:-1])
            _check(lines[-1], dict(engine="interpreter", samples=count,
                                  checked=count, status="ok"), "warm summary")
            history.append(dict(rebuilt=sorted(rebuilt), reused=len(reply["reused"]),
                                plan_reused=reply["plan_reused"]))
    finally:
        (work / leaf).write_text(original)
        finish(warm, 1)
    return history


def run(binary, orc, quick):
    report = dict(compiler=digest(binary), orc=digest(orc) if orc else None, sources={}, cases={})
    if not quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with TemporaryDirectory(prefix="xumi-control-") as tmp:
        work = Path(tmp)
        for path in files():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_bytes(v1_source(path).read_bytes())
            report["sources"][str(path)] = digest(work / path)
        report["refusals"] = boundaries(work, binary)
        for case in plans():
            path = work / "vectors.jsonl"
            path.write_text(vectors_text(case))
            record = dict(samples=len(case.vectors), vectors=digest(path), state_bits=case.state_bits)
            for variant in variants(case):
                try:
                    record[variant] = trial(work, binary, orc, quick, case, variant)
                except Exception as exc:
                    raise RuntimeError(f"{case.key} {variant}: {exc}") from exc
            if tuple(case.params.values()) == DEFAULTS.get(case.name):
                record["session"] = session(work, binary, case)
            report["cases"][case.key] = record
    require(report["compiler"] == digest(binary) and (not orc or report["orc"] == digest(orc))
            and report["sources"] == {str(p): digest(v1_source(p)) for p in files()},
            "compiler or design sources changed during the run")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware checks")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = run(args.compiler.resolve(), args.orc and args.orc.resolve(), args.quick)
    text = json.dumps(result, sort_keys=True, indent=2, ensure_ascii=False)
    if args.json:
        args.json.write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
