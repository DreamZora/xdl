"""Exercise Core32 across live simulation, RTL and generic gate regressions."""

from dataclasses import dataclass
from hashlib import sha256
import json
import re
from types import SimpleNamespace

from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import check_hierarchy, invoke, success
from ...syntax.verify_rtl import ROOT, ToolFailure, run
from . import live, rtl, session
from .oracle import GRAPH, vectors

TOP = "Core32.xum"


@dataclass(frozen=True)
class Mutation:
    original: str
    replacement: str
    sample: int
    signal: str
    actual: int


def digest(data):
    return sha256(data).hexdigest()


def faults(work, commands, rows, mutations, fault_context):
    top = work / TOP
    source = top.read_text()
    results = {}
    for name, mutation in mutations.items():
        old, new = mutation.original, mutation.replacement
        sample, pin = mutation.sample, mutation.signal
        value = rows[sample-1][1][pin]
        mutated = edit(source, old, new)
        location, = [i for i, line in enumerate(mutated.splitlines(), 1)
                     if line.strip().startswith(f"drive {pin} = ")]
        detail = (f"sample {sample} phase=after signal={pin} "
                  f"expected={value} actual={mutation.actual}")
        try:
            top.write_text(mutated)
            for engine, command in commands.items():
                result = invoke(work, command, "--sim", "vectors.jsonl")
                pattern = (rf"Core32\.xum:{location}:\d+: E_MISMATCH: {detail} "
                           r"inputs=.+ in Core32 \{\} \(end column \d+\)\n")
                if result.returncode != 1 or not re.fullmatch(pattern, result.stderr):
                    raise ValueError(f"{engine}: expected {detail}, got {result.stderr[:300]}")
                prefix = result.stdout.splitlines()
                if len(prefix) != sample-1:
                    raise ValueError(f"{engine}: wrong prefix length for {name}")
                for i, line in enumerate(prefix):
                    _, after, before = rows[i]
                    live.observe(line, i+1, before or None, after, name)
            for target in ("sv", "v"):
                result = rtl.check(work, commands["interpreter"], rows[:sample], target, (sample, pin))
                if result["actual"] != mutation.actual:
                    raise ValueError(f"{target}: unexpected fault {result}")
            results[name] = dict(source=f"{TOP}:{location}", instance="Core32",
                                 **fault_context(sample), **result)
        finally:
            top.write_text(source)
    return results


def command_for(compiler):
    return [compiler, TOP, *[arg for name in GRAPH if name != "Core32"
                             for arg in ("--lib", name + ".xum")]]


def locate(plans, sample):
    """Resolve a global sample to its program and current instruction."""
    for case, rows, _ in plans:
        if 0 < sample <= len(rows):
            order = sum(old["retire"] for pins, _, old in rows[:sample-1] if not pins["rst"])
            return case, order
        sample -= len(rows)
    raise ValueError("sample outside all programs")


def replay(work, compiler, orc, scenarios, mutations, fault_context, *, swaps=False):
    report = dict(sources={}, cases={})
    for name in GRAPH:
        file = f"{name}.xum"
        data = (ROOT / "examples/rv32" / file).read_bytes()
        report["sources"][file] = digest(data)
        (work / file).write_bytes(data)
    commands = {"interpreter": command_for(compiler)}
    if orc:
        commands["orc"] = [*command_for(orc), "--engine", "orc"]
    rows = []
    plans = []
    for case in scenarios:
        group, summary = vectors(case, rows[-1][1] if rows else {})
        plans.append((case, group, summary))
        report["cases"][case.name] = dict(samples=len(group), commits=len(case.commits),
                                          seed=case.seed, fault=case.fault, **summary)
        rows.extend(group)
    payload = vectors_text(SimpleNamespace(vectors=rows))
    (work / "vectors.jsonl").write_text(payload)
    report.update(samples=len(rows), vectors_sha256=digest(payload.encode()),
                  commits=sum(len(case.commits) for case, _, _ in plans),
                  tools=[run(work, *cmd).splitlines()[0] for cmd in
                         ((compiler, "--version"), ("iverilog", "-V"), ("yosys", "-V"))])
    def describe(sample):
        return fault_context(*locate(plans, sample))

    try:
        report["engines"] = {
            name: dict(binary_sha256=digest(command[0].read_bytes()),
                       samples=live.replay(work, command, plans, name))
            for name, command in commands.items()
        }
        command = commands["interpreter"]
        modules = json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"]
        check_hierarchy(modules, GRAPH)
        report["nodes"] = {name: len(module["nodes"]) for name, module in modules.items()}
        report["rtl"] = {target: rtl.check(work, command, rows, target) for target in ("sv", "v")}
        report["mutations"] = faults(work, commands, rows, mutations, describe)
    except (ValueError, ToolFailure) as error:
        match = re.search(r"sample (\d+)", str(error))
        if not match or not 0 < int(match[1]) <= len(rows):
            raise
        raise ValueError(f"{error}\n{describe(int(match[1]))}") from error
    if swaps:
        report["sessions"] = {engine: session.check(work, cmd, engine)
                              for engine, cmd in commands.items()}
    for engine, cmd in commands.items():
        if digest(cmd[0].read_bytes()) != report["engines"][engine]["binary_sha256"]:
            raise ValueError(f"{engine} compiler changed during the run")
    return report
