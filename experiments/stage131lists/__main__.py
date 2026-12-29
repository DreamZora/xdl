"""Host-only audit: isolated hot edits against independent truth tables and four hardware paths."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import check_hierarchy
from ..stage13.cases import Case
from ..stage78lang import require
from ..stage96.runner import EMIT
from ..stage97.components import FORMATS
from ..stage121.__main__ import first_difference, hardware, replace

HERE = Path(__file__).resolve().parent


def samples(edited):
    # Each entry names the source bit of one output bit, LSB first.
    pins = ([0, 1, 1, 6, 7, 8, 9, 9, 2, 3, 4, 5, 5] if edited else
            [8, 9, 9, 0, 1, 2, 2, 3, 4, 5, 6, 7, 7])
    rows = [(dict(raw=x), dict(result=sum(((x >> i) & 1) << j for j, i in enumerate(pins))))
            for x in range(1024)]
    widths = (2, 4, 4) if edited else (2, 3, 5)
    sites = {f"widen$gen${k}": f"extend$W${w}" for k, w in zip((16, 12, 4), widths, strict=True)}
    return Case("samples", {}, dict(raw=10), dict(result=13), rows), sites


def events(edited):
    # Search active inputs in specified priority order, without modeling a tree.
    order = (3, 1, 4, 0, 2) if edited else (2, 0, 3, 1, 4)
    rows = []
    for x in range(1024):
        values = [(x >> (2 * i)) & 3 for i in order]
        rows.append((dict(codes=x), dict(selected=next((v for v in values if v), 0))))
    sites = {f"choose$gen${i}": "prefer" for i in (9, 7, 6, 8)}
    return Case("events", {}, dict(codes=10), dict(selected=2), rows), sites


def edits(top, explicit):
    if top == "events":
        if explicit:
            return ([("[3,9,2,6]", "[3,9,7,6]"), ("[1,4,0,7]", "[1,4,0,2]")],
                    [("[3,9,2,6]", "[3,9,2,7]"), ("[1,4,0,7]", "[1,4,0,6]")],
                    [("[3,9,2,6]", "[3,9,2,8]")])
        return ([("id=6, left=2", "id=6, left=7"), ("id=8, left=6, right=7", "id=8, left=6, right=2")],
                [("left=6, right=7", "left=7, right=6")], [("left=6", "left=8")])
    if explicit:
        return ([("[3,5,2]", "[2,4,4]"), ("[2,0,1]", "[0,2,1]")],
                [("[2,0,1]", "[0,2,1]")], [("[16,12,4]", "[16,12,12]")])
    return ([("{id=12, width=3}, {id=4, width=5}, {id=16, width=2}",
              "{id=16, width=2}, {id=4, width=4}, {id=12, width=4}")],
            [("id, 16), $index(INPUTS.id, 12", "id, 12), $index(INPUTS.id, 16")],
            [("id=4,", "id=12,")])


def check(work, spec, reply):
    case, sites = spec
    require(reply["ok"], reply.get("diagnostic"))
    verify_trace(case, "\n".join(map(json.dumps, reply["trace"])))
    graph = {case.name: sites, **{key: {} for key in sites.values()}}
    a = reply["artifacts"]
    check_hierarchy(a["netmap"]["definitions"], graph)
    require(all(n["op"] in ("ref", "slice", "cat")
                for n in a["ir"]["definitions"][case.name]["nodes"]), case.name)
    costs = {fmt: hardware(work, case, graph, fmt, a[fmt]) for fmt in FORMATS}
    if case.name == "samples":
        require(all(c["combinational"] == 0 for c in costs.values()), costs)
    return dict(sites=sites, costs=costs, vectors=len(case.vectors))


def project(compiler, root, work, oracle, leaf, explicit):
    original, changed = oracle(False), oracle(True)
    top = original[0].name
    filename = top + ".xdl"
    source = ((HERE / "explicit" if explicit else HERE) / filename).read_text()
    (root / filename).write_text(source)
    shutil.copy(HERE / leaf, root)
    (root / "base.jsonl").write_text(vectors_text(original[0]))
    (root / "edit.jsonl").write_text(vectors_text(changed[0]))
    pin, = changed[0].inputs
    (root / "bad.jsonl").write_text(
        vectors_text(changed[0]).splitlines(keepends=True)[0] +
        json.dumps({"inputs": {pin: 1024}}) + "\n")
    run = isolated_run(root, compiler)

    def session(requests, status):
        body = "".join(json.dumps(r) + "\n" for r in requests).encode()
        return [json.loads(line) for line in run("--session-v1", data=body, status=status).splitlines()]

    base = dict(version=1, top=filename, libs=[leaf], emit=EMIT, sim="base.jsonl")
    edit, swap, fault = [dict(base, overlays={"/project/" + filename: replace(source, changes)})
                         for changes in edits(top, explicit)]
    edit["sim"] = "edit.jsonl"
    bad_vector = dict(edit, sim="bad.jsonl")
    initial, warm, hot, rejected, restored, invalid, retried, bad, undo = session(
        [base, base, edit, fault, edit, bad_vector, edit, swap, base], 1)
    clean, = session([edit], 0)
    for a, b in [(warm, initial), (hot, clean), (restored, clean), (retried, clean), (undo, initial)]:
        require(a["ok"] and b["ok"], a.get("diagnostic") or b.get("diagnostic"))
        require(a["artifacts"] == b["artifacts"] and a["trace"] == b["trace"], top)
    require(warm["plan_reused"] and restored["plan_reused"] and not hot["plan_reused"], top)
    vector = invalid["diagnostic"]
    require(not invalid["ok"] and "artifacts" not in invalid and invalid["trace"] == hot["trace"][:1]
            and vector["code"] == "E_VECTOR" and vector["event"] == dict(kind="sample", index=2)
            and vector["primary"]["file"] == filename and vector["secondary"]["file"] == "bad.jsonl"
            and vector["secondary"]["line"] == 2 and f"{pin}=1024" in vector["message"], vector)
    diag = rejected["diagnostic"]
    require(not rejected["ok"] and "artifacts" not in rejected and not rejected.get("trace"), diag)
    require(diag["code"] == ("E_NAME" if top == "events" else "E_DUP"), diag)
    if top == "events":
        require(diag["instance"] == "events.choose$gen$8" and "winner[8]" in diag["message"], diag)
    elif not explicit:
        require("INPUTS.id[0]" in diag["message"] and "INPUTS.id[1]" in diag["message"], diag)
    expected = (7, "selected", 2, 1) if top == "events" else (2, "result", 8, 1)
    event = first_difference(initial, bad, expected)
    result = dict(original=check(work, original, initial), edited=check(work, changed, hot),
                  rebuilt=hot["rebuilt"], reused=hot["reused"], swap=event,
                  invalid_vector={k: vector[k] for k in ("code", "message", "event", "secondary")})
    return result, {k: diag[k] for k in ("code", "primary", "instance", "message")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    for oracle, leaf in [(samples, "extend.xdl"), (events, "prefer.xdl")]:
        with TemporaryDirectory() as project_dir, TemporaryDirectory() as synthesis:
            args = (compiler, Path(project_dir), Path(synthesis), oracle, leaf)
            old, before = project(*args, True)
            new, after = project(*args, False)
            require(old == new, (old, new))
            results[oracle.__name__] = dict(**new, invalid=dict(explicit=before, records=after))
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
