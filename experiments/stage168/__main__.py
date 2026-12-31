"""Check the public grouped arbiter and both service baselines with independent senders."""

import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang.replay import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140math.__main__ import hardware
from .oracle import suite

HERE = Path(__file__).resolve().parent
CASES = [(5, 8), (1, 1), (2, 4), (3, 65)]
TOPS = ["frame", "writeback"]
# Each tuple identifies a specific mistake and the first externally wrong pin.
FAULTS = {
    "no_hold": ("= active ?", "= (active & dst.ready) ?", 2, (3, "before", "grant", 16, 1)),
    "rotate_each": ("dst.ready & tail", "dst.ready", 1, (4, "after", "ready", 16, 1)),
    "release_gap": ("!finished : locked", "!finished : 0", 1, (5, "after", "ready", 0, 1)),
    "tail_seen": ("dst.ready & tail", "tail", 1, (6, "after", "grant", 16, 1)),
    "other_last": ("selected & last", "selected & shl(last, 1)", 1,
                   (2, "before", "final_item", 0, 1)),
}


def faults(work, compiler, top, req, good, pins, synthesize):
    path = work / "lib/std/stream/group_arbiter.xdl"
    source = path.read_text()
    result = {}
    for label, (old, new, count, witness) in FAULTS.items():
        require(source.count(old) == count, label)
        bad = dict(req, overlays={str(path): source.replace(old, new)})
        build = {key: value for key, value in bad.items() if key != "sim"}
        _, altered, fail, restored = session(work, compiler, [req, build, bad, req])
        diagnostic = fail["diagnostic"]
        require(altered["ok"] and diagnostic["code"] == "E_MISMATCH", diagnostic)
        event = diagnostic["event"]
        require(tuple(event[key] for key in ("index", "phase", "signal", "expected", "actual"))
                == witness, (label, diagnostic))
        require(fail["trace"] == good["trace"][:witness[0]-1], label)
        require(restored["ok"] and all(restored[k] == good[k] for k in ("artifacts", "trace")), label)
        if synthesize:
            hardware(work, top, altered["artifacts"], *pins, fault=witness)
        result[label] = dict(first=witness, location=diagnostic["primary"])
    return result


def isolated(run, top, n, w, rows, engine):
    name = top + ".xdl"
    cmd = [name, "--library-root", "lib", "-P", f"N={n}", "-P", f"W={w}"]
    answer = run(*cmd, "--engine", engine, "--sim", "vectors.jsonl")
    want = expected(rows)
    want[-1]["engine"] = engine
    require(list(map(json.loads, answer.splitlines())) == want, (top, n, w, engine))


def check_state(art, top, variant, n, w):
    ir = art["ir"]
    defs = ir.get("definitions", {top: ir})
    registers = sum(pin["width"] for unit in defs.values() for pin in unit["signals"].values()
                    if pin["role"] == "register")
    arb_bits = {"plain": 2 * n, "group": n + 1, "item": n}
    require(registers == arb_bits[variant] + (w if top == "frame" else 4*w), (variant, registers))
    if variant == "group":
        leaf, = (name for name in defs if name != top)
        require(leaf.startswith("std$stream$$group_arbiter$"), leaf)
        payload = defs[leaf]["type_parameters"]["T"]
        if top == "frame":
            require(payload["type"] == f"uint[{w}]", payload)
        else:
            require([(f["name"], f["width"], f["low"]) for f in payload["fields"]]
                    == [("addr", 2, w), ("word", w, 0)], payload)
    return registers


def check_ports(work, run, top):
    name = top + ".xdl"
    text = (work / name).read_text()
    run(name, "--emit", "sv", error="E_IMPORT")
    cmd = ["--library-root", "lib"]
    run(name, *cmd, "-P", "N=0", error="E_PARAM")
    for old, new, error in ((", last = last", "", "E_PORT"), ("Lanes", "Other", "E_TYPE")):
        (work / "bad.xdl").write_text(text.replace(old, new))
        run("bad.xdl", *cmd, "--emit", "sv", error=error)
    for fmt in ("v", "sv", "rtlil", "gates"):
        require(b"group_arbiter" in run(name, *cmd, "--emit", fmt), (top, fmt))


def exercise(work, compiler, jit, synthesize, top, variant):
    origin = HERE if variant == "group" else HERE / variant
    name = f"{top}.xdl"
    if variant == "group":
        text = edit((origin / name).read_text(), "import trial.packet", "import std.stream as packet")
        (work / name).write_text(text)
    else:
        copyfile(origin / name, work / name)
    run = isolated_run(work, compiler, runtime=RUNTIME)
    orc = isolated_run(work, jit, runtime=()) if jit else None
    if variant == "group":
        check_ports(work, run, top)
        if orc:
            check_ports(work, orc, top)
    results = []
    requests = []
    for n, w in CASES:
        kinds = ["item" if variant == "item" else "group"]
        if variant != "plain":
            kinds.append("tails")
        for kind in kinds:
            inputs, outputs, rows, counts = suite(top, n, w, kind)
            if top == "frame" and (n, w) == CASES[0] and kind == "group":
                short = list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines()))
                require(short == rows[:10], "stale sample")
            write_rows(work, rows, "vectors.jsonl")
            isolated(run, top, n, w, rows, "interpreter")
            if orc:
                isolated(orc, top, n, w, rows, "orc")
            vector = f"{n}-{w}-{kind}.jsonl"
            write_rows(work, rows, vector)
            req = dict(version=1, params=dict(N=n, W=w), emit=EMIT, top=name,
                       library_roots=["lib"], sim=vector)
            good, = session(work, compiler, [req])
            require(good["ok"] and good["trace"] == expected(rows), (top, req, good.get("diagnostic")))
            art = good["artifacts"]
            pins = inputs, outputs, rows
            result = dict(n=n, w=w, service=kind, cycles=len(rows), **counts)
            result["state"] = check_state(art, top, variant, n, w)
            if synthesize:
                result["cost"] = hardware(work, top, art, *pins)
                for cost in result["cost"].values():
                    require(cost["flops"] <= result["state"], cost)
                    if (n, w) == CASES[0]:
                        require(cost["depth"] <= 30, (top, variant, cost))
            if (n, w) == CASES[0] and variant == "group" and kind == "group":
                result["faults"] = faults(work, compiler, top, req, good, pins, synthesize)
            results.append(result)
            requests.append((req, good))

    sequence = requests + [requests[0]] * 2
    actual = session(work, compiler, [req for req, _ in sequence])
    for reply, (_, good) in zip(actual, sequence, strict=True):
        require(all(reply[k] == good[k] for k in ("artifacts", "trace")), "stale plan")
    require(not actual[-1]["rebuilt"] and actual[-1]["plan_reused"], "plan not reused")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--stdlib", type=Path, default=HERE.parents[1] / "stdlib")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    jit = args.jit.resolve(strict=True) if args.jit else None
    report = dict(engines=["interpreter", "orc"] if jit else ["interpreter"],
                  hardware=not args.simulation_only)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(args.stdlib, work / "lib")
        for top in TOPS:
            report[top] = {kind: exercise(work, compiler, jit, report["hardware"], top, kind)
                           for kind in ("plain", "item", "group")}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
