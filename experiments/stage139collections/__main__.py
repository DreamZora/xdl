"""Two isolated edit/reject/undo sessions with explicit and generated topologies."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy
from ..stage78lang import require
from ..stage96.runner import EMIT
from ..stage97.components import FORMATS
from ..stage121.__main__ import first_difference, hardware, replace
from . import ring, watchdog

HERE = Path(__file__).resolve().parent


def check(work, spec, reply):
    case, sites = spec
    verify_trace(case, "\n".join(map(json.dumps, reply["trace"])))
    graph = {case.name: sites, **{key: {} for key in sites.values()}}
    a = reply["artifacts"]
    check_hierarchy(a["netmap"]["definitions"], graph)
    for node in a["ir"]["definitions"][case.name]["nodes"]:
        require(node["op"] in ("ref", "slice", "cat", "const", "bit_at"), node)
    costs = {fmt: hardware(work, case, graph, fmt, a[fmt]) for fmt in FORMATS}
    if case.name == "ring":
        require(all(c["combinational"] == 0 for c in costs.values()), costs)
    return dict(sites=sites, costs=costs, samples=len(case.vectors))


def project(compiler, root, work, oracle, leaf, plain):
    original, changed = oracle.spec(False), oracle.spec(True)
    top = original[0].name
    filename = top + ".xdl"
    source = ((HERE / "plain" if plain else HERE) / filename).read_text()
    (root / filename).write_text(source)
    shutil.copy(HERE / leaf, root)
    (root / "base.jsonl").write_text(vectors_text(original[0]))
    (root / "edit.jsonl").write_text(vectors_text(changed[0]))
    run = isolated_run(root, compiler)

    def session(requests, status):
        body = "".join(json.dumps(r) + "\n" for r in requests).encode()
        return [json.loads(line) for line in run("--session-v1", data=body, status=status).splitlines()]

    base = dict(version=1, top=filename, libs=[leaf], emit=EMIT, sim="base.jsonl")
    edit, swap, fault = [dict(base, overlays={"/project/" + filename: replace(source, changes)})
                         for changes in oracle.edits(plain)]
    edit["sim"] = "edit.jsonl"
    initial, warm, hot, rejected, restored, bad, undo = session(
        [base, base, edit, fault, edit, swap, base], 1)
    clean, = session([edit], 0)
    for a, b in [(warm, initial), (hot, clean), (restored, clean), (undo, initial)]:
        require(a["ok"] and b["ok"], a.get("diagnostic") or b.get("diagnostic"))
        require(a["artifacts"] == b["artifacts"] and a["trace"] == b["trace"], top)
    require(warm["plan_reused"] and restored["plan_reused"] and not hot["plan_reused"], top)
    diag = rejected["diagnostic"]
    require(not rejected["ok"] and "artifacts" not in rejected and not rejected.get("trace"), diag)
    require(diag["code"] == oracle.ERROR[plain] and diag["primary"]["file"] == filename, diag)
    event = first_difference(initial, bad, oracle.FIRST)
    return dict(original=check(work, original, initial), edited=check(work, changed, hot),
                rebuilt=hot["rebuilt"], reused=hot["reused"], swap=event,
                rejected={k: diag[k] for k in ("code", "primary", "instance", "message")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    for oracle, leaf in [(ring, "lane.xdl"), (watchdog, "timer.xdl")]:
        with TemporaryDirectory() as project_dir, TemporaryDirectory() as synthesis:
            args = (compiler, Path(project_dir), Path(synthesis), oracle, leaf)
            before, after = [project(*args, plain) for plain in (True, False)]
            for key in ("original", "edited", "swap"):
                require(before[key] == after[key], (leaf, key))
            results[oracle.spec(False)[0].name] = dict(
                **after, rejected_plain=before["rejected"])
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
