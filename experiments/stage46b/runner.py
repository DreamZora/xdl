"""Build each case from ordinary sources and replay every emitted circuit in isolation."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.legacy_release import source as v1_source
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..baselines.runner import check_fault
from ..stage6a.oracle import vectors_text, _samples, _check
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..syntax.verify_rtl import ROOT, run

HERE = Path("experiments/stage46b")
LIB = Path("stdlib/std")
KEY = "std.coding=stdlib/std/coding.xum"
PUBLIC = ("XBinaryToGray", "XGrayToBinary", "XOneHotDecode", "XOneHotEncode", "XMux",
          "XZeroCount", "XPopCount", "XReduce")
MEMBERS = (*PUBLIC, "XCount8", "XPad64")
EXPLICIT = dict(Lane32=Path("examples/rv32/Lane32.xum"), Cordic=Path("examples/dsp/Cordic.xum"))
SHIFT = Path("examples/dsp/CordicShift.xum")
FAULTS = {
    "Word_W8": (LIB/"XReduce.xum", "drive parity = ", "drive parity = !", (1, "after", "parity", 0, 1)),
    "Select_N3_W2": (LIB/"XMux.xum", "sel <= (N - 1)", "1", (4, "after", "valid", 0, 1)),
    "Lane32": (HERE/"Lane32.xum", "N = 4](index = offset)", "N = 4](index = offset ^ 1)",
               (1, "after", "byte_en", 1, 2)),
    "Cordic": (HERE/"Cordic.xum", "bit_at(axis.one_hot, 3) ? opposite", "bit_at(axis.one_hot, 3) ? radius",
               (19, "after", "dbg_y", 3557553, 636751)),
}
UNKNOWN = {"Word_W8": "unknown_word", "Select_N3_W2": "unknown_select"}


def prepare(work, exe, name, explicit=False):
    top = EXPLICIT[name] if explicit else HERE/f"{name}.xum"
    cmd = [exe, str(top)]
    paths = [top]
    if name == "Cordic":
        cmd += ["--lib", str(SHIFT)]
        paths.append(SHIFT)
    if not explicit:
        cmd += ["--library", KEY]
        paths += [LIB/f"{n}.xum" for n in ("coding", *MEMBERS)]
    for path in paths:
        (work/path).parent.mkdir(parents=True, exist_ok=True)
        (work/path).write_bytes(v1_source(path).read_bytes())
    return cmd, paths


def source_checks(work, cmd, paths, explicit):
    src = json.loads(success(invoke(work, cmd, "--emit", "sources")))
    files = {str(p): digest(work/p) for p in paths}
    require({f["path"]: f["sha256"] for f in src["files"]} == files, "source drift")
    if not explicit:
        binding, = src["bindings"]
        require(binding["key"] == "std.coding" and binding["library"] == "Coding"
                and binding["local"] == "C", "wrong binding")
        flags = {row["name"]: row["public"] for row in src["files"]
                 if row.get("key") == "std.coding" and row["kind"] == "module"}
        require(flags == {n: n in PUBLIC for n in MEMBERS}, "wrong visibility")
    return files


def hierarchy(work, cmd, case, explicit, files):
    data = success(invoke(work, cmd, "--emit", "netmap"))
    meta = json.loads(data)
    require(meta["sources"] == files, "stale map")
    graph = {}
    sites = {}
    for symbol, unit in meta["definitions"].items():
        path = Path(unit["source"])
        lines = (work/path).read_bytes().splitlines()
        require(token(lines, unit["at"]).decode() == path.stem, "wrong definition")
        if path.parent == LIB:
            spec = "".join(f"${key}${value}" for key, value in unit["parameters"].items())
            require(symbol == f"std$coding$${path.stem}{spec}", f"wrong specialization {symbol}")
        graph[symbol] = {}
        for key, loc in unit["instances"].items():
            require(token(lines, loc["source"]).decode() == key, "wrong instance")
            graph[symbol][key] = loc["definition"]
    def walk(label, symbol):
        sites[label] = symbol
        for key, child in graph[symbol].items():
            walk(label+"."+key, child)

    walk(case.name, case.name)
    require(sites == meta["paths"] and set(sites.values()) == graph.keys(), "missing or unreachable logic")
    direct = sorted(meta["definitions"][s]["module"].removeprefix("std$coding$$") for s in graph[case.name].values())
    expected = {
        "Word": [n for n in PUBLIC if n != "XMux"], "Select": ["XMux"], "Encoder": ["XBinaryToGray"],
        "Lane32": [] if explicit else ["XMux", "XMux", "XOneHotDecode"],
        "Cordic": ["CordicShift"]*2 + ([] if explicit else ["XOneHotDecode"] + ["XMux"]*5),
    }
    require(direct == sorted(expected[case.name]), f"unexpected calls {direct}")
    return graph, meta["outputs"], sha256(data.encode()).hexdigest()


def unknown(work, name, target, text):
    src = "raw.v"
    if target in ("sv", "v"):
        src = f"original.{target}"
        (work/src).write_text(text)
    run(work, "iverilog", "-g2012", "-s", name, "-o", "probe", src, ROOT/HERE/"unknown.sv")
    require(run(work, "vvp", "probe").strip() == "PASS", "lost unknown probe")


def simulate(work, cmd, case, engine, fault):
    result = invoke(work, cmd, "--sim", "vectors.jsonl", "--engine", engine, "--batch-size", "67")
    if fault:
        check_fault(result, cmd, case, fault)
        return "detected"
    lines = success(result).splitlines()
    count = len(case.vectors)
    require(len(lines) == count + 1, "incomplete trace")
    _samples(case, lines[:-1])
    _check(lines[-1], dict(engine=engine, status="ok", samples=count, checked=count), "completion")
    return "passed"


def execute(exe, orc, case, variant, quick):
    with TemporaryDirectory(prefix="xumi-code-") as tmp:
        work = Path(tmp)
        explicit = variant == "explicit"
        cmd, paths = prepare(work, exe, case.name, explicit)
        fault = None
        if variant == "fault":
            path, old, new, fault = FAULTS[case.key]
            (work/path).write_text(edit((work/path).read_text(), old, new))
        files = source_checks(work, cmd, paths, explicit)
        for k, v in case.params.items():
            cmd += ["-P", f"{k}={v}"]
        graph, outputs, mapping = hierarchy(work, cmd, case, explicit, files)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        engines = {"interpreter": simulate(work, cmd, case, "interpreter", fault)}
        if orc:
            jit = [orc, *cmd[1:]]
            if case.key == "Select_N16_W65":
                refusal(work, [*jit, "--sim", "vectors.jsonl", "--engine", "orc"], "E_TARGET", "1040 bits")
                engines["orc"] = "E_TARGET"
            else:
                engines["orc"] = simulate(work, jit, case, "orc", fault)
        costs = {}
        probe = UNKNOWN.get(case.key) if not fault else None
        if not quick:
            for target in FORMATS:
                text = success(invoke(work, cmd, "--emit", target))
                require(sha256(text.encode()).hexdigest() == outputs[target]["sha256"], "output drift")
                costs[target] = replay(work, case, graph, target, text, fault, case.state_bits)
                if probe:
                    unknown(work, probe, target, text)
        return dict(samples=len(case.vectors), vectors=digest(work/"vectors.jsonl"), netmap=mapping,
                    first_difference=fault, state_bits=case.state_bits, engines=engines, cost=costs,
                    unknown_before=probe if not quick else None,
                    outputs={k: x["sha256"] for k, x in outputs.items()})


def boundaries(exe):
    with TemporaryDirectory(prefix="xumi-code-bad-") as tmp:
        work = Path(tmp)
        cmd, _ = prepare(work, exe, "Word")
        errors = {"unbound": refusal(work, cmd[:2], "E_IMPORT", "std.coding"),
                  "zero": refusal(work, [*cmd, "-P", "W=0"], "E_PARAM", "positive W")}
        invalid = [exe, "Bad.xum", "--library", KEY]
        for name in MEMBERS:
            if name == "XBinaryToGray":
                continue
            param = "N" if name.startswith("XOneHot") or name == "XMux" else "W"
            limit = 16 if name == "XMux" else 64
            extra = f"[{param}={limit+1}]" if name in PUBLIC else ""
            (work/"Bad.xum").write_text("import std.coding as C\nmodule Bad(in d: bit, out q: bit) { "
                f"inst x = C.{name}{extra}() drive q = d }}\n")
            if name in PUBLIC:
                errors[name] = refusal(work, invalid, "E_CONSTRAINT", f"{param} <= {limit} failed")
            else:
                errors[name] = refusal(work, invalid, "E_VISIBILITY", name)
        original = success(invoke(work, cmd, "--emit", "netmap"))
        (work/"map.json").write_text(original)
        path, old, new, _ = FAULTS["Word_W8"]
        text = (work/path).read_text()
        (work/path).write_text(edit(text, old, new))
        verify = [*cmd, "--verify-map", "map.json"]
        errors["stale"] = refusal(work, verify, "E_STALE_MAP", "XReduce.xum")
        (work/path).write_text(text)
        success(invoke(work, verify))
        require(original == success(invoke(work, cmd, "--emit", "netmap")), "failed map recovery")
        return errors
