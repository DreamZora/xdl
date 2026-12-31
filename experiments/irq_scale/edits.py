"""Check IRQ fanout edits, topology changes and recovery in V1 sessions (Linux)."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.edits import clean, measure_steps, message, normalized, run_sessions, vectors
from ..rtl_map.__main__ import check_files, invoke
from ..stage5.runner import edit
from ..stage7d.check_session import request
from ..stage7d.long_session import CACHE, apply
from .generate import materialize
from .model import suite

ACTIVE = {"IrqTree", "IrqBank", "IrqCell"}
CLOCK = """timing for IrqTree {
    clock clk = 10ns
    input claim relative rising(clk) min 0.2ns max 1.1ns
}
"""
BANKS = 32
LANE = 1 << 31
FULL = (1 << 32) - 1
SAMPLES = 1 + BANKS


def project(banks):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        if materialize(root, banks=banks) != "IrqTree":
            raise ValueError("wrong IRQ tree top")
        return {p.name: p.read_text() for p in sorted(root.glob("*.xum"))}


def sweep(banks, *, latched=False, drain=False, spare=False):
    """Read every group. Either pulse its diagonal bit or claim its top lane."""
    if drain and not latched:
        raise ValueError("drain requires all sources pending")
    pending, enabled = FULL if latched else 0, LANE if drain else 0
    idle = dict(rst=0, bank=0, configure=0, mask=0, claim=0)
    idle.update({f"events{i}": 0 for i in range(banks)})
    if spare:
        idle["spare"] = 0
    reset = dict(pending=pending, enabled=enabled, irq=int(drain),
                 winner=31 if drain else 0, accepted=0)
    yield dict(idle, rst=1), reset, None
    for i in range(banks):
        pins = dict(idle, bank=i, claim=int(drain))
        if spare:
            pins["spare"] = (i + 1) % 2
        pre = dict(reset, winner=32*i + 31 if drain else 0, accepted=int(drain))
        if drain:
            # Claim only the first masked-in bit of the current bank.
            more = int(i + 1 < banks)
            after = dict(pre, pending=FULL ^ LANE, irq=more, accepted=more,
                         winner=32*(i+1) + 31 if more else 0)
        else:
            pins[f"events{i}"] = 1 << i
            after = dict(pre, pending=pending | (1 << i))
        yield pins, after, pre


def workload(sources):
    initial = sources | {"board.xumt": CLOCK, "read.jsonl": vectors(sweep(BANKS)),
                         "Unused.xum": "module Unused(in x: bit, out y: bit) { drive y = x }\n"}
    yield "initial", initial, ACTIVE
    s = initial | {"Unused.xum": edit(initial["Unused.xum"], "= x", "= !x")}
    yield "unrelated", s, set()
    s = s | {"board.xumt": edit(CLOCK, "max 1.1ns", "max 1.2ns")}
    yield "budget", s, set()
    leaf = edit(s["IrqCell.xum"], "reg latched: bit = 0", "reg latched: bit = 1")
    s = s | {"IrqCell.xum": leaf, "read.jsonl": vectors(sweep(BANKS, latched=True))}
    yield "shared_reset", s, ACTIVE
    yield "stale_expected", s | {"read.jsonl": initial["read.jsonl"]}, "E_MISMATCH"
    yield "repair_expected", s, set()
    broken = edit(leaf, "drive pending = latched", "drive pending = missing_latch")
    yield "broken_leaf", s | {"IrqCell.xum": broken}, "E_NAME"
    yield "repair_leaf", s, set()
    bank = edit(s["IrqBank.xum"], "reg enables: uint[32] = 0", f"reg enables: uint[32] = {LANE}")
    s = s | {"IrqBank.xum": bank, "read.jsonl": vectors(sweep(BANKS, latched=True, drain=True))}
    yield "group_mask", s, {"IrqTree", "IrqBank"}
    tree = edit(s["IrqTree.xum"], "in clk: clock,", "in clk: clock, in spare: bit,")
    s = s | {"IrqTree.xum": tree, "read.jsonl": vectors(sweep(BANKS, latched=True, drain=True, spare=True))}
    yield "interface", s, {"IrqTree"}
    yield "restore", initial, ACTIVE


def verify(label, expected, reply):
    if isinstance(expected, str):
        d = reply.get("diagnostic")
        if reply["ok"] is not False or not d or d["code"] != expected:
            raise ValueError(f"{label}: expected {expected}, got {d}")
        if expected == "E_NAME":
            if (d["instance"] != "IrqTree.group0.line0" or d["primary"]["file"] != "IrqCell.xum"
                    or d["secondary"]["file"] != "IrqBank.xum"):
                raise ValueError(f"{label}: wrong cell context {d}")
        else:
            event = d["event"]
            if (reply["trace"] or event["index"] != 1 or event["phase"] != "after"
                    or event["signal"] != "pending" or event["expected"] != 0 or event["actual"] != FULL):
                raise ValueError(f"{label}: wrong first divergence {d}")
        return dict(outcome=expected, diagnostic=d)
    if reply["ok"] is not True:
        raise ValueError(f"{label}: {reply.get('diagnostic')}")
    cache = {k: reply[k] for k in CACHE}
    if (sorted(cache["rebuilt"]) != sorted(expected)
            or sorted(cache["reused"]) != sorted(ACTIVE - expected)
            or cache["plan_reused"] is not (not expected)
            or cache["timing_rebound"] is not (bool(expected) or label == "budget")):
        raise ValueError(f"{label}: unexpected invalidation {cache}")
    timing = reply["artifacts"]["timing"]
    budget, = timing["io_budgets"]
    limit = "11/10" if label in ("initial", "unrelated", "restore") else "6/5"
    if budget["port"] != "claim" or budget["max_ns"] != limit:
        raise ValueError(f"{label}: stale budget {budget}")
    if len(timing["clock_bindings"]) != 33*BANKS:
        raise ValueError(f"{label}: wrong clock fanout")
    summary = dict(status="ok", engine="interpreter", samples=SAMPLES, checked=SAMPLES)
    if len(reply["trace"]) != SAMPLES+1 or reply["trace"][-1] != summary:
        raise ValueError(f"{label}: incomplete sweep")
    return dict(outcome="ok", **cache)


def measure(binary, folder, process, steps):
    return dict(measure_steps(binary, folder, process, steps, "IrqTree.xum",
                              workload(project(BANKS)), verify),
                samples=SAMPLES, banks=BANKS, sources=BANKS*32)


def walk(binary, folder, process):
    """Cross the 1,000 instance boundary and restore two earlier input sets."""
    previous, fingerprints, history = {}, {}, []
    for banks in (30, 31, 32, 31, 30):
        rows, _ = suite(banks, quick=True)
        files = project(banks) | {"board.xumt": CLOCK, "read.jsonl": vectors(rows)}
        apply(folder, previous, files)
        previous = files
        req = message("IrqTree.xum", files, ["ir", "map", "sv", "v", "timing"])
        if history:
            invoke(folder, binary, req, "--verify-map", "map", error="E_STALE_MAP")
        reply = request(process, req)
        changed = {"IrqTree"} if history else ACTIVE
        if (reply["ok"] is not True or sorted(reply["rebuilt"]) != sorted(changed)
                or sorted(reply["reused"]) != sorted(ACTIVE-changed)
                or reply["timing_rebound"] is not True or reply["plan_reused"] is not False):
            raise ValueError(f"{banks} banks: invalid switch {reply.get('diagnostic')}")
        summary = dict(status="ok", engine="interpreter", samples=len(rows), checked=len(rows))
        if reply["trace"][-1] != summary or len(reply["trace"]) != len(rows)+1:
            raise ValueError(f"{banks} banks: incomplete replay")
        artifacts = reply["artifacts"]
        check_files(folder, binary, req, artifacts)
        paths = {f"IrqTree.group{i}": "IrqBank" for i in range(banks)}
        paths.update({f"IrqTree.group{i}.line{j}": "IrqCell" for i in range(banks) for j in range(32)})
        bindings = artifacts["timing"]["clock_bindings"]
        if (artifacts["map"]["paths"] != paths | {"IrqTree": "IrqTree"}
                or len(bindings) != banks*33
                or {b["instance"]: b["definition"] for b in bindings} != paths
                or any(b["port"] != "clk" or b["root_port"] != "clk" for b in bindings)):
            raise ValueError(f"{banks} banks: wrong path or clock expansion")
        fresh, _ = clean(binary, files, req)
        if normalized(reply) != fresh:
            raise ValueError(f"{banks} banks: stale incremental response")
        fingerprint = sha256(fresh.encode()).hexdigest()
        if fingerprints.setdefault(banks, fingerprint) != fingerprint:
            raise ValueError(f"{banks} banks: restoration changed outputs")
        history.append(dict(banks=banks, children=len(paths), clock_bindings=len(bindings),
                            rebuilt=reply["rebuilt"], samples=len(rows), response_sha256=fingerprint))
    return history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=1000)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if args.steps < 1 or (args.json.exists() and args.json.samefile(args.compiler)):
        parser.error("require positive steps and an output separate from the compiler")
    report = run_sessions(args.compiler.resolve(strict=True), args.steps, walk, measure)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{len(report['configurations'])} IRQ snapshots, {args.steps} edits, "
          f"{report['session']['expected_errors']} expected faults, all fresh builds matched")


if __name__ == "__main__":
    main()
