"""Cross-domain migrations; compare explicit, legacy and new implementations."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage6a.oracle import _samples, vectors_text
from ...stage22.hardware import replay
from ...stage46b import word
from ...stage46b.runner import HERE as GROUP
from ...stage78lang import require
from ...stage80second import CORDIC_SHIFT, cases, source
from . import BASE, FORMATS, LIB, ROOT, compile_xumi
from .defaults import lower
from .select import migrate, options


def project(work, compiler, jit, case, text, lib):
    entry = work / (case.name + ".xum")
    entry.write_text(text)
    args = [entry.name]
    if case.name == "Cordic":
        args += ["--lib", CORDIC_SHIFT]
    if lib:
        args += ["--library-root", lib]
    if case.name == "Word":
        args += ["-P", "W=" + str(case.params["W"])]
    cmd = [compiler, *args]
    meta = json.loads(compile_xumi(work, *cmd, "--emit", "netmap"))
    graph = {symbol: {k: v["definition"] for k, v in unit["instances"].items()}
             for symbol, unit in meta["definitions"].items()}
    if lib:
        for unit in meta["definitions"].values():
            path = Path(unit["source"])
            if path.name not in (entry.name, "CordicShift.xum"):
                require(path.is_relative_to(lib), path)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    for name, exe in [("interpreter", compiler), ("orc", jit)]:
        trace = compile_xumi(work, exe, *args, "--sim", "vectors.jsonl", "--engine", name).splitlines()
        footer = json.loads(trace.pop())
        count = len(case.vectors)
        require(footer == dict(engine=name, status="ok", samples=count, checked=count), footer)
        _samples(case, trace)
    costs = {}
    for fmt in FORMATS:
        folder = work / fmt
        folder.mkdir()
        output = compile_xumi(work, *cmd, "--emit", fmt)
        costs[fmt] = replay(folder, case, graph, fmt, output, None, case.state_bits)
    return dict(samples=len(case.vectors), lines=len(text.splitlines()), cost=costs, graph=graph)


def run(compiler, jit, key, lib):
    report = {}

    def check(case, text, root):
        with TemporaryDirectory() as tmp:
            return project(Path(tmp), compiler, jit, case, text, root)

    for case, _ in cases():
        versions = {"explicit": check(case, source(case.name, "explicit"), None)}
        for arm in ("mux", "decode", "both"):
            text = source(case.name, "std-" + arm)
            versions["old-" + arm] = check(case, text, BASE)
            versions[arm] = check(case, migrate(text, key), lib)
        report[case.name] = versions
    if key == "trial":
        text = (ROOT / GROUP / "Word.xum").read_text()
        current = re.sub(r"C\.(X\w+)", lambda m: "coding." + lower(m[1]),
                         text.replace("import std.coding as C", "import trial.coding"))
        for width in (1, 5, 8, 17, 64):
            case = word(width)
            report["Word" + str(width)] = {"old": check(case, text, BASE),
                                           "candidate": check(case, current, LIB)}
    return report


if __name__ == "__main__":
    print(json.dumps(run(*options()), sort_keys=True, indent=2))
