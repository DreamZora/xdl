"""Check typed lanes and explicit wiring against service and grouping histories."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import require
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140math.__main__ import hardware

from .oracle import workload

HERE = Path(__file__).resolve().parent
CASES = [(3, 5), (1, 1), (2, 4), (5, 9), (3, 65)]
TOPS = ("dispatch", "audio")
MUTATIONS = [
    ("arbitrate", "dst.ready ? shl(remaining, 1) : remaining", "shl(remaining, 1)",
     ((3, "before", "grant", 4, 1), (3, "before", "winner", 4, 1))),
    ("route", "shl(unit, index)", "unit",
     ((2, "before", "offers", 4, 1), (3, "before", "ready", 1, 0))),
    ("join_many", "pop ? take : (full | take)", "full | take",
     ((45, "after", "can_ack", 4, 7), (5, "after", "ready", 0, 1))),
]


def source(top, key, variant="library"):
    directory = HERE if variant == "library" else HERE / variant
    text = (directory / f"{top}.xum").read_text()
    return text if key == "trial.arb" else text.replace("trial.arb", "std.stream as arb")


def check_layout(art, top, n, w, key):
    defs = art["ir"]["definitions"]
    leaves = defs[top]["instances"].values()
    require(len(defs) == 4 and len(leaves) == 3, list(defs))
    checked = set()
    for call in leaves:
        ident = call["definition"]
        require(ident.startswith(key.replace(".", "$") + "$$"), ident)
        module = ident.split("$$")[1].split("$")[0]
        checked.add(module)
        body = defs[ident]
        t = body["type_parameters"]["T"]
        if top == "dispatch":
            require(t["name"] == "Job" and t["fields"][1]["width"] == w, t)
        else:
            require(t["type"] == f"sint[{w}]", t)
        for pin in ("src_data", "dst_data"):
            signal = body["signals"][pin]
            if (module, pin) in (("arbitrate", "dst_data"), ("route", "src_data")):
                if top == "dispatch":
                    require(signal["layout"] == t, signal)
                else:
                    require(signal["type"] == t["type"], signal)
            else:
                layout = signal["layout"]
                require(layout["name"] == "Lanes" and layout["shape"] == [n], signal)
                element = "element_layout" if top == "dispatch" else "element"
                require(layout[element] == t.get("type", t), signal)
        bits = sum(s["width"] for s in body["signals"].values() if s["role"] == "register")
        declared = {"arbitrate": n, "route": 0, "join_many": n * (t["width"] + 1)}
        require(bits == declared[module], (module, bits, declared))
    require(checked == {"arbitrate", "route", "join_many"}, checked)


def faults(work, compiler, key, top, request, good, pins, simulation_only):
    source_dir = work / "lib" / ("std/stream" if key == "std.stream" else "trial")
    changes = {}
    for module, old, new, witnesses in MUTATIONS:
        path = source_dir / (module + ".xum")
        text = path.read_text()
        require(text.count(old) == 1, module)
        changes[module] = dict(overlays={str(path): text.replace(old, new)}), witnesses[TOPS.index(top)]
    join = source_dir / "join_many.xum"
    changes["wrong_type"] = dict(overlays={
        str(join): join.read_text().replace("Lanes", "Other")}), "E_TYPE"
    changes["zero_lanes"] = dict(params=dict(N=0)), "E_PARAM"
    changes["missing_root"] = dict(library_roots=[]), "E_IMPORT"
    errors = {}
    for name, (change, want) in changes.items():
        bad = dict(request, **change)
        check = {k: v for k, v in bad.items() if k != "sim"}
        _, build, fail, retry = session(work, compiler, [request, check, bad, request])
        cold, = session(work, compiler, [bad])
        diag = fail["diagnostic"]
        require(not fail["ok"] and diag == cold["diagnostic"], (name, diag))
        require(retry["ok"] and all(good[k] == retry[k] for k in ("trace", "artifacts")), name)
        if isinstance(want, str):
            require(not build["ok"] and build["diagnostic"] == diag and diag["code"] == want, diag)
            require(diag["primary"]["column"] < diag["primary"]["end_column"], diag)
            errors[name] = dict(code=want, at=diag["primary"])
        else:
            require(build["ok"] and diag["code"] == "E_MISMATCH", diag)
            event = diag["event"]
            require(tuple(event[k] for k in ("index", "phase", "signal", "expected", "actual"))
                    == want, (name, event))
            require(fail["trace"] == good["trace"][:want[0]-1], name)
            if not simulation_only:
                hardware(work, top, build["artifacts"], *pins, fault=want)
            errors[name] = want
    return errors


def exercise(work, compiler, top, key, simulation_only):
    name = f"{top}.xum"
    requests = []
    for n, w in CASES:
        filename = f"in-{n}-{w}.jsonl"
        write_rows(work, workload(top, n, w)[2], filename)
        requests.append(dict(version=1, params=dict(N=n, W=w), emit=EMIT,
                             top=name, sim=filename, library_roots=["lib"]))
    variants = ["plain", "library"]
    if top == "audio":
        variants.append("direct_data")
    for variant in variants:
        (work / name).write_text(source(top, key, variant))
        replies = session(work, compiler, [*requests, requests[0], requests[0]])
        for i, ((n, w), req) in enumerate(zip(CASES, requests, strict=True)):
            inputs, outputs, rows, totals = workload(top, n, w)
            reply = replies[i]
            require(reply["ok"], reply.get("diagnostic"))
            require(reply["trace"] == expected(rows), (top, n, w, "wrong trace"))
            art = reply["artifacts"]
            cold, = session(work, compiler, [req])
            require(cold["artifacts"] == art and cold["trace"] == reply["trace"], req)
            result = dict(top=top, n=n, width=w, variant=variant, steps=len(rows),
                          observations=2 * len(rows) - 1, transactions=totals)
            if variant != "plain":
                check_layout(art, top, n, w, key)
                if i == 0 and variant == "library":
                    result["errors"] = faults(work, compiler, key, top, req, reply,
                                              (inputs, outputs, rows), simulation_only)
            if not simulation_only:
                result["cost"] = hardware(work, top, art, inputs, outputs, rows)
            print(json.dumps(result), flush=True)
        require(all(reply["artifacts"] == replies[0]["artifacts"] and
                    reply["trace"] == replies[0]["trace"] for reply in replies[-2:]), "undo")
        require(not replies[-1]["rebuilt"] and replies[-1]["plan_reused"], "plan reuse")


def isolated(work, compiler, key, top, static):
    run = isolated_run(work, compiler, runtime=() if static else RUNTIME)
    name = f"{top}.xum"
    (work / name).write_text(source(top, key))
    cmd = (name, "--library-root", "lib")
    run(name, "--emit", "sv", error="E_IMPORT")
    run(*cmd, "-P", "N=0", error="E_PARAM")
    for fmt in ("v", "sv", "rtlil", "gates"):
        text = run(*cmd, "--emit", fmt)
        require(all(leaf.encode() in text for leaf, *_ in MUTATIONS), (fmt, top))
    for n, w in CASES:
        rows = workload(top, n, w)[2]
        write_rows(work, rows, "valid.jsonl")
        if top == "dispatch" and (n, w) == (3, 5):
            short = list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines()))
            require(short == rows[:6], "stale example")
        for engine in (("interpreter", "orc") if static else ("interpreter",)):
            answer = run(*cmd, "-P", f"N={n}", "-P", f"W={w}",
                         "--engine", engine, "--sim", "valid.jsonl")
            want = expected(rows)
            want[-1]["engine"] = engine
            require(list(map(json.loads, answer.splitlines())) == want, (top, n, w, engine))
            print(top, n, w, want[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    parser.add_argument("--simulation-only", action="store_true")
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    root = args.library_root.resolve(strict=True)
    exe = args.compiler.resolve(strict=True)
    key = "std.stream" if (root / "std/stream.xum").is_file() else "trial.arb"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(root, work / "lib")
        for design in TOPS:
            if not args.static_orc:
                exercise(work, exe, design, key, args.simulation_only)
            isolated(work, exe, key, design, args.static_orc)
