"""Run the frozen roster and the independent edits on the interpreter and four exports."""
import argparse
from difflib import SequenceMatcher
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.holdout import submitted
from experiments.baselines.runner import FORMATS, hardware
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage96.runner import equal, session
from experiments.stage107.bind import bind

from .sealed import oracle

HERE = Path(__file__).resolve().parent
ROSTER = HERE / "roster"
STARTERS = HERE / "starters"
ROOT = HERE.parents[2]
PICK = ROOT / "experiments/stage105/pick_2d.xum"
TRANSPOSE = PICK.with_name("transpose.xum")


def sample(exe, case, source, libs=(), *, layout=None, fault=None):
    """Replay cold and hot, retaining observations for every output, also after synthesis."""
    with TemporaryDirectory(prefix="xumischedule-") as tmp:
        work = Path(tmp)
        top = case.name + ".xum"
        (work / top).write_text(source)
        (work / "rows.jsonl").write_text(vectors_text(case))
        query = dict(version=1, top=top, libs=[str(p) for p in libs], emit=[*FORMATS, "netmap", "signature"])
        if PICK in libs:
            query["library_roots"] = [str(ROOT / "stdlib")]
        if fault == "E_TYPE":
            query["emit"] = ["signature"]
        else:
            query["sim"] = "rows.jsonl"
        cold, hot = session(work, exe, [query, query])
        if fault:
            for reply in (cold, hot):
                equal(reply["ok"], False, case.name)
                diagnostic = reply["diagnostic"]
                equal(diagnostic["code"], fault, "diagnostic")
            equal(hot["diagnostic"], cold["diagnostic"], "repeated diagnostic")
            return cold["diagnostic"]
        for reply in (cold, hot):
            equal(reply.get("diagnostic"), None, case.name)
            verify_trace(case, "\n".join(map(json.dumps, reply["trace"])))
        equal(cold["artifacts"], hot["artifacts"], "exports")
        equal((cold["plan_reused"], hot["plan_reused"], hot["rebuilt"]), (False, True, []), "hot plan")
        art = cold["artifacts"]
        if layout:
            for kind, pins in layout.items():
                for pin, expected in pins.items():
                    equal(art["signature"][kind][pin]["layout"]["name"], expected, pin)
        graph = {name: {site: inst["definition"] for site, inst in node.get("instances", {}).items()}
                 for name, node in art["netmap"]["definitions"].items()}
        costs = {}
        for fmt in FORMATS:
            hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, art[fmt], None, 0)
            module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            costs[fmt] = logic(module)
            equal(costs[fmt]["flops"], 0, "state")
        return dict(samples=len(case.vectors), hardware=costs, paths=art["netmap"]["paths"])


def seating(exe):
    case = Case("seat", {}, dict(board=60, row=2, col=3), dict(person=4, hit=1), list(oracle.grid(3, 5)))
    plain = (ROSTER / "plain.xum").read_text()
    view = (ROSTER / "seat.xum").read_text()
    transpose = view.replace("    inst found", """    inst turn = transpose[R = 3, C = 5, W = 4](words = board)
    inst found""").replace("(words = board, row", "(words = turn.columns, row")
    return dict(plain=sample(exe, case, plain), view=sample(exe, case, view, [PICK]),
                swapped=sample(exe, case, transpose, [PICK, TRANSPOSE], fault="E_MISMATCH"))


def badges(exe):
    template = (ROSTER / "badge.xum.in").read_text()
    results = {}
    for name in ("Person", "Shift"):
        top = "badge_" + name.lower()
        case = Case(top, {}, dict(first=4, second=4, take=1), dict(chosen=4), list(oracle.badges()))
        layout = dict(inputs=dict(first=name, second=name), outputs=dict(chosen=name))
        plain = (ROSTER / (top + ".xum")).read_text()
        typed = bind(template, name)
        results[name] = dict(plain=sample(exe, case, plain, layout=layout),
                             bound=sample(exe, case, typed, layout=layout))
        if name == "Shift":
            wrong = typed.replace("in first: Shift", "in first: Person").replace(
                "    enum Shift", "    struct Person { team: uint[2], desk: uint[2] }\n    enum Shift")
            results["wrong"] = sample(exe, case, wrong, fault="E_TYPE")
    return results


def wiring(exe, contract, top, child, missing=None):
    check = subprocess.run([sys.executable, "-m", "xumi_tools", "wiring", "check", contract, top,
                            "--lib", child, "--compiler", exe], cwd=ROOT,
                           text=True, capture_output=True, timeout=60)
    if not missing:
        equal(check.returncode, 0, check.stderr)
        return "accepted"
    equal(check.returncode, 1, check.stderr)
    if not all(token in check.stderr for token in ["E_WIRING:", *missing]):
        raise ValueError(check.stderr)
    return check.stderr.strip().replace(str(ROOT) + "/", "").replace(str(top.parent) + "/", "")


def routing(exe):
    case = Case("handoff", {}, dict(active=4, relief=4, reserve=1), dict(now=4, later=4),
                list(oracle.handoff()))
    initial = (ROSTER / "handoff.xum").read_text()
    child = ROSTER / "relay.xum"
    variants = {
        "original": initial,
        "named_reorder": initial.replace("current = primary, standby = substitute",
                                         "standby = substitute, current = primary"),
        "miswire": initial.replace("primary = active", "primary = relief")
                          .replace("substitute = relief", "substitute = active"),
    }
    results = {}
    with TemporaryDirectory() as tmp:
        top = Path(tmp) / "handoff.xum"
        for name, source in variants.items():
            top.write_text(source)
            wrong = name == "miswire"
            checks = ("handoff.route.current", "expected handoff.active", "got handoff.relief") if wrong else ()
            results[name] = dict(
                direct=wiring(exe, ROSTER / "direct.json", top, child),
                origin=wiring(exe, ROSTER / "origin.json", top, child, checks),
                observed=sample(exe, case, source, [child], fault="E_MISMATCH" if wrong else None),
            )
    return results


def scored(arm, timing):
    folder = submitted(HERE / "answers") / arm
    starter = STARTERS / arm if arm.startswith("filters-") else STARTERS
    allowed = ({file.name for file in starter.iterdir()} if starter != STARTERS
               else {arm.split("-")[0] + ".xum"})
    equal({file.name for file in folder.iterdir()}, allowed, f"{arm} challenge files")
    added = removed = 0
    for name in allowed:
        old = (starter / name).read_text().splitlines()
        new = (folder / name).read_text().splitlines()
        for op, i, j, k, m in SequenceMatcher(None, old, new).get_opcodes():
            if op != "equal":
                added += m - k
                removed += j - i
    duration = (timing["finish_ns"] - timing["start_ns"]) / 1e9
    if not 0 < duration <= 900 or timing["first_exit"] != 0:
        raise ValueError(f"{arm}: missed deadline or failed public validation")
    return dict(changed=sorted(allowed), added=added, removed=removed, seconds=round(duration, 3))


def paired(exe):
    times = json.loads((HERE / "collection/times.json").read_text())
    results = {name: scored(name, times[name]) for name in times}
    for arm in ("old", "new"):
        name = "bins-" + arm
        source = (submitted(HERE / "answers") / name / "bins.xum").read_text()
        case = Case("bins", {}, dict(items=18, bank=1, slot=2), dict(item=3, valid=1), list(oracle.bins()))
        results[name]["circuit"] = sample(exe, case, source, [PICK] if arm == "new" else [])
        name = "scales-" + arm
        top = submitted(HERE / "answers") / name / "scales.xum"
        case = Case("scales", {}, dict(load=3, tare=3, bypass=1), dict(net=3), list(oracle.scales()))
        child = STARTERS / "weigh.xum"
        rule = STARTERS / ("direct.json" if arm == "old" else "origin.json")
        mismatch = ("scales.unit.gross", "expected scales.load", "got scales.tare")
        results[name]["start"] = wiring(exe, rule, STARTERS / "scales.xum", child,
                                         mismatch if arm == "new" else ())
        results[name]["end"] = wiring(exe, rule, top, child)
        results[name]["circuit"] = sample(exe, case, top.read_text(), [child])
        name = "filters-" + arm
        folder = submitted(HERE / "answers") / name
        for payload in ("Event", "Tag"):
            top = "filters_" + payload.lower()
            if arm == "new":
                source = bind((folder / "filters.xum.in").read_text(), payload)
            else:
                source = (folder / (top + ".xum")).read_text()
            case = Case(top, {}, dict(left=3, right=3, right_ok=1, reject=1),
                        dict(result=3), list(oracle.filters()))
            layout = dict(inputs=dict(left=payload, right=payload), outputs=dict(result=payload))
            results[name][payload] = sample(exe, case, source, layout=layout)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--verify", action="store_true", help="require the recorded diagnostics and hardware counts")
    args = parser.parse_args()
    program = args.compiler.resolve(strict=True)
    report = dict(seats=seating(program), routing=routing(program), badges=badges(program), edits=paired(program))
    if args.verify:
        equal(report, json.loads((HERE / "results.json").read_text().replace(".xdl", ".xum")), "recorded run")
        print("PASS: three roster views and six independent edits")
    else:
        print(json.dumps(report, indent=2))
