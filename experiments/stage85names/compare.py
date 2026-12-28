"""Keep the old binding as an independent reference, never infer it from a suggestion."""
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..round2.names.runner import check_outputs
from ..round_robin.oracle import score, stimulus, vectors
from ..stage6a.oracle import verify_trace
from ..stage82patch.check import interpret, stimuli
from ..stage82patch.oracle import replay
from . import check, digest, inspect


def rename(item, table):
    if isinstance(item, dict):
        mapped = {table.get(k, k): rename(v, table) for k, v in item.items()
                  if k not in ("column", "end_column")}
        check(len(mapped) == len(item.keys()-{"column", "end_column"}), "signal collision")
        return mapped
    if isinstance(item, list):
        return [rename(v, table) for v in item]
    return table.get(item, item) if isinstance(item, str) else item


def normalize(ir, owner, new, old):
    """Canonicalize in the binding owner, not in unrelated submodule scopes."""
    # Only the affected definition and its callers change. Never globally
    # replace a token like valid_out used independently in other modules.
    if "definitions" not in ir:
        ir = {"definitions": {ir["module"]: ir}}
    defs = ir["definitions"]
    for module, d in defs.items():
        table = {}
        if d["module"] == owner:
            table = {new: old, f"{module}.{new}": f"{module}.{old}"}
        for name, inst in d.get("instances", {}).items():
            if defs[inst["definition"]]["module"] != owner:
                continue
            inst["outputs"] = rename(inst["outputs"], {new: old})
            for prefix in (name, f"{module}.{name}"):
                table[f"{prefix}.{new}"] = f"{prefix}.{old}"
        defs[module] = rename(d, table)
    return ir


def transaction(work, cmd):
    rows = list(vectors())
    (work/"rows.jsonl").write_text(stimulus(rows))
    proc = subprocess.run([*cmd, "--sim", "rows.jsonl"], cwd=work, capture_output=True,
                          check=True, text=True, timeout=20)
    case = SimpleNamespace(vectors=[(i, after, before or after) for i, before, after in rows])
    verify_trace(case, proc.stdout)
    decoded = [json.loads(line) for line in proc.stdout.splitlines()[:-1]]
    counts = score(((pins, v["before"], v["after"]) for (pins, _, _), v in zip(rows, decoded, strict=True)))
    return dict(samples=len(rows), trace=digest(proc.stdout), score=counts)


def memory(work, exe, modified):
    rows, _ = replay(modified)
    stimuli(work, rows)
    check(interpret(work, exe, modified, rows) is None, "patch replay")
    return dict(events=len(rows)*3, trace=digest((work/"events.stdout").read_text()))


def cells(work):
    script = ("read_rtlil out.gates; hierarchy -check -auto-top; flatten -noscopeinfo; "
              "synth -noabc; check -assert; write_json synth.json")
    subprocess.run(["yosys", "-q", "-p", script], cwd=work, check=True,
                   stdout=subprocess.PIPE, timeout=30)
    modules = json.loads((work/"synth.json").read_text())["modules"]
    top, = modules.values()
    return Counter(cell["type"] for cell in top["cells"].values())


def compare(exe, top, owner, old, variants, mode=None):
    results, costs = {}, {}
    reference = None
    for new, files in variants.items():
        reply = inspect(exe, top, files, ["ir"])
        check(reply["ok"], reply.get("diagnostic"))
        ir = normalize(reply["artifacts"]["ir"], owner, new, old)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, text in files.items():
                (work/name).write_bytes(text.encode())
            cmd = [exe, top, *(x for f in files if f != top for x in ("--lib", f))]
            outputs = check_outputs(work, cmd, new, owner)
            if mode:
                costs[new] = cells(work)
            trace = None
            if mode == "transaction":
                trace = transaction(work, cmd)
            elif mode:
                trace = memory(work, exe, mode == "modified")
        if reference is None:
            check(new == old, "expected explicit baseline first")
            reference = (ir, trace)
        check((ir, trace) == reference, f"graph or trace changed with {new}")
        results[new] = outputs
    ir, trace = reference
    counts = Counter(n["op"] for d in ir["definitions"].values() for n in d["nodes"])
    check(all(value == costs[old] for value in costs.values()), "synthesized cell counts changed")
    return dict(graph=digest(json.dumps(ir, sort_keys=True)), nodes=counts, outputs=results, trace=trace,
                cells=costs)
