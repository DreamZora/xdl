"""Cross-check typed and packed lookups against coordinate and signed-number oracles."""
from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.baselines.runner import FORMATS, hardware
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage96.runner import equal, session

from . import oracle

HERE = Path(__file__).resolve().parent


def costs(work, case, art):
    graph = {name: {site: inst["definition"] for site, inst in node.get("instances", {}).items()}
             for name, node in art["netmap"]["definitions"].items()}
    result = {}
    for fmt in FORMATS:
        stats = hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, art[fmt], None, 0)
        equal(stats["sha256"], art["netmap"]["outputs"][fmt]["sha256"], "netmap")
        top = json.loads((work / "mapped.json").read_text())["modules"][case.name]
        result[fmt] = logic(top)
        equal(result[fmt]["flops"], 0, "combinational")
    return result


def faults(work, exe, req, expected):
    first = {
        "axes": (2, "after", "amount", 24, 29),
        "encoding": (1, "after", "deficit", 1, 0),
        "missing_bounds": (4, "after", "hit", 0, 1),
    }
    results = {}
    for name, (old, new, code) in oracle.FAULTS.items():
        file = work / ("inventory.xum" if name == "shape" else "locator.xum")
        bad = dict(req, overlays={str(file): edit(file.read_text(), old, new)})
        start, fail, restored = session(work, exe, [req, bad, req])
        cold, = session(work, exe, [bad])
        for key in ("diagnostic", "trace", "artifacts"):
            equal(fail.get(key), cold.get(key), name + " cold error")
            equal(restored.get(key), expected.get(key), name + " restore")
            equal(start.get(key), expected.get(key), name + " baseline")
        error = fail["diagnostic"]
        equal(error["code"], code, name)
        result = dict(code=code, line=error["primary"]["line"], column=error["primary"]["column"])
        if code == "E_MISMATCH":
            event = error["event"]
            fields = ("index", "phase", "signal", "expected", "actual")
            equal(tuple(event[key] for key in fields), first[name], name)
            result.update((key, event[key]) for key in fields)
        results[name] = result
    return results


def replay(exe, case, folder, *, mutations=False):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        top = case.name + ".xum"
        libs = ["locator.xum"] if case.name == "inventory" else []
        for file in [top, *libs]:
            (work / file).write_text((folder / file).read_text())
        (work / "rows.jsonl").write_text(vectors_text(case))
        req = dict(version=1, top=top, libs=libs, library_roots=[str(Path("stdlib").resolve())],
                   emit=[*FORMATS, "signature", "netmap"], sim="rows.jsonl")
        cold, hot = session(work, exe, [req, req])
        for answer in (cold, hot):
            equal(answer.get("diagnostic"), None, case.name)
            verify_trace(case, "\n".join(map(json.dumps, answer["trace"])))
        equal(hot["artifacts"], cold["artifacts"], "warm artifacts")
        equal((cold["plan_reused"], hot["plan_reused"], hot["rebuilt"]), (False, True, []), "cache")
        art = cold["artifacts"]
        result = dict(samples=len(case.vectors), hardware=costs(work, case, art))
        if mutations:
            result["faults"] = faults(work, exe, req, cold)
        return result


def edits(original, changed):
    matcher = SequenceMatcher(a=original.splitlines(), b=changed.splitlines(), autojunk=False)
    differences = [row[1:] for row in matcher.get_opcodes() if row[0] != "equal"]
    return dict(added=sum(j2-j1 for _, _, j1, j2 in differences),
                removed=sum(i2-i1 for i1, i2, _, _ in differences))


def check_seed(exe, case):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = "inspect.xum"
        (work / source).write_text((HERE / "edit" / source).read_text())
        (work / "rows.jsonl").write_text(vectors_text(case))
        reply, = session(work, exe, [dict(version=1, top=source, sim="rows.jsonl")])
        equal(reply["diagnostic"]["code"], "E_MISMATCH", "starter must fail the new oracle")
        event = reply["diagnostic"]["event"]
        return {key: event[key] for key in ("index", "signal", "expected", "actual")}


def check(exe):
    stock = Case("inventory", {}, dict(stock=90, floor=2, aisle=1, bin=2),
                 dict(hit=1, deficit=1, amount=5, corner=5), list(oracle.inventory()))
    probe = Case("inspect", {}, dict(values=48, sample=2, lane=2, active=1),
                 dict(ok=1, reading=4, colder=1), list(oracle.thermometry()))
    report = {"inventory": {}, "thermometry": {}, "starter": check_seed(exe, probe)}
    original = (HERE / "edit/inspect.xum").read_text()
    for arm in ("plain", "array"):
        report["inventory"][arm] = replay(exe, stock, HERE / "inventory" / arm, mutations=arm == "array")
        folder = submitted(HERE / "answers") / arm
        submissions = sorted(folder.glob("*/inspect.xum"))
        result = replay(exe, probe, submissions[-1].parent)
        result["drafts"] = len(submissions)
        result.update(edits(original, submissions[-1].read_text()))
        report["thermometry"][arm] = result
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    report = check(args.compiler.resolve(strict=True))
    if args.verify:
        equal(report, json.loads((HERE / "results.json").read_text()), "archive")
    else:
        print(json.dumps(report, indent=2))
