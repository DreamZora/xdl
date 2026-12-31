"""Replay released and trial programs in separate directories with identical input contracts."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, check_fault, hardware
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage13.hardware import logic
from . import TOPS, cases, library
from .faults import INVALID, mutations
from .plain import source


def matrix(legacy):
    for case, counts in (*cases(), *library.cases()):
        for variant in ("plain", "compact", "native", "native-compact"):
            if variant.startswith("native") and legacy:
                continue
            if variant.endswith("compact") and case.name != "ClaimSet":
                continue
            if case.name in TOPS:
                faults = mutations(case, variant)
            else:
                faults = library.faults(case, variant == "native")
            for key, change in {"correct": None, **faults}.items():
                yield f"{case.key}/{variant}/{key}", (case, variant, counts, change)


def prepare(work, exe, case, variant, change):
    if case.name in TOPS:
        top = case.name+".xum"
        (work/top).write_text(source(case, variant))
        cmd = [exe, top, "-P", "N="+str(case.params["N"])]
    else:
        cmd = library.cmd(exe, work, case, variant == "native")
    if not change:
        return cmd, None
    path, orig, new, fault = change
    text = (work/path).read_text()
    (work/path).write_text(edit(text, orig, new))
    n, phase, pin, want, got = fault
    require(phase == "after" and case.vectors[n-1][1][pin] == want != got, fault)
    return cmd, dict(source=str(path), line=text[:text.index(orig)].count("\n")+1,
                     first_difference=list(fault))


def signature(work, cmd, case):
    data = json.loads(success(invoke(work, cmd, "--emit", "signature")))
    contract = {}
    for kind, ports in (("inputs", case.inputs), ("outputs", case.outputs)):
        require({k: v["width"] for k, v in data[kind].items()} == ports, f"wrong {kind}")
        contract[kind] = {k: v["type"] for k, v in data[kind].items()}
    if case.domains:
        actual, = data["domains"].values()
        require((actual["clock"], actual["edge"]) == ("clk", "rising"), "changed clock")
        reset = actual["reset"]
        require(reset["active_high"] and reset["signal"] == "rst" and reset["mode"] == "sync",
                "changed reset")
    else:
        require(not data["domains"], "unexpected clock domain")
    return contract


def hierarchy(work, cmd, case):
    data = success(invoke(work, cmd, "--emit", "netmap", timeout=60))
    meta = json.loads(data)
    files = {str(f.relative_to(work)): digest(f) for f in work.rglob("*.xum")}
    require(files == meta["sources"], "incomplete source map")
    graph, lines = {}, {}
    for name, unit in meta["definitions"].items():
        path = unit["source"]
        text = (work/path).read_text().splitlines()
        lines[path] = sum(bool(line.split("//", 1)[0].strip()) for line in text)
        graph[name] = {key: site["definition"] for key, site in unit["instances"].items()}
        for site in unit["instances"].values():
            require("inst " in text[site["source"]["line"]-1], "missing instance location")
    paths = {}

    def walk(prefix, key):
        paths[prefix] = key
        for inst, child in graph[key].items():
            walk(prefix+"."+inst, child)

    walk(case.name, case.name)
    require(paths == meta["paths"] and set(paths.values()) == set(graph), "wrong hierarchy")
    actual = Counter(meta["definitions"][name]["module"].split("$$")[-1] for name in paths.values())
    expected = {case.name: 1}
    if case.name == "CountTop":
        expected.update(XCount8=8, XPad64=1, XPopCount=1)
    if case.name == "DelayTop":
        expected["XDelay"] = 1
    require(actual == expected, (actual, expected))
    signals = meta["definitions"][case.name]["signals"]
    drivers = {k: signals[k]["drivers"]["drive"]["source"] for k in case.outputs}
    locations = {k: [p["line"], p["column"]] for k, p in drivers.items()}
    for pin, (n, _) in locations.items():
        require("drive " in (work/cmd[1]).read_text().splitlines()[n-1], f"unmapped driver {pin}")
    summary = dict(sources=files, lines=lines, paths=paths, drivers=locations,
                   netmap=sha256(data.encode()).hexdigest())
    return summary, graph, meta["outputs"]


def simulate(work, cmd, engine, case, expected):
    result = invoke(work, cmd, "--sim", "vectors.jsonl", "--engine", engine,
                    "--batch-size", "67", timeout=60)
    if expected:
        diagnostic = check_fault(result, cmd, case, expected)
        return dict(status="detected", driver=diagnostic)
    text = success(result)
    body, completion = text.rstrip("\n").rsplit("\n", 1)
    end = json.loads(completion)
    require(end["engine"] == engine, "engine selection changed")
    end["engine"] = "interpreter"  # Reuse the exact full-output verifier for both engines.
    verify_trace(case, body+"\n"+json.dumps(end))
    return dict(status="passed", samples=sha256((body+"\n").encode()).hexdigest())


def execute(exe, orc, quick, case, variant, counts, change):
    with TemporaryDirectory(prefix="xumi-52-public-") as tmp:
        work = Path(tmp)
        cmd, failure = prepare(work, exe, case, variant, change)
        fault = failure["first_difference"] if failure else None
        contract = signature(work, cmd, case)
        mapping, graph, expected = hierarchy(work, cmd, case)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        engines = {engine: simulate(work, [program, *cmd[1:]], engine, case, fault)
                   for engine, program in (("interpreter", exe), ("orc", orc))}
        require(engines["interpreter"] == engines["orc"], "engine disagreement")
        if fault:
            require(mapping["drivers"][fault[2]] == engines["orc"]["driver"],
                    "fault did not identify output driver")
        results = {}
        if not quick:
            for fmt in FORMATS:
                text = success(invoke(work, cmd, "--emit", fmt, timeout=60))
                summary = hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, text,
                                   fault, case.state_bits)
                require(summary["sha256"] == expected[fmt]["sha256"], "output drift")
                module = json.loads((work/"mapped.json").read_bytes())["modules"][case.name]
                if case.name in TOPS:
                    module["ports"]["ready_out"] = module["ports"]["dst_ready"]
                    module["ports"]["ready_in"] = module["ports"]["src_ready"]
                results[fmt] = dict(sha256=summary["sha256"], bytes=summary["bytes"],
                                    mapped=digest(work/"mapped.v"), **logic(module))
        return dict(samples=len(case.vectors), vectors=digest(work/"vectors.jsonl"), coverage=counts,
                    state=case.state_bits, signature=contract, engines=engines,
                    mutation=failure, hardware=results, **mapping)


def invalid(exe):
    entries = {}
    with TemporaryDirectory(prefix="xumi-52-invalid-") as tmp:
        work = Path(tmp)
        for key, (top, old, new) in INVALID.items():
            case = next(c for c, _ in cases() if c.name == top)
            path = top+".xum"
            text = source(case, "native")
            (work/path).write_text(edit(text, old, new))
            result = invoke(work, [exe, path], "--emit", "ir")
            diagnostic = result.stderr.strip()
            require(result.returncode == 1 and not result.stdout and
                    re.match(rf"{path}:\d+:\d+: E_[A-Z_]+: ", diagnostic), (key, diagnostic))
            entries[key] = dict(edited_line=text[:text.index(old)].count("\n")+1,
                                diagnostic=diagnostic)
    return entries
