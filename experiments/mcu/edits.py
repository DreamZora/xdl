"""Verify real firmware/configuration changes, then time repeated MCU edits on Linux."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.edits import clean, measure_steps, message, normalized, run_sessions, vectors
from ..rtl_map.__main__ import check_files, invoke
from ..rv32.core.oracle import GRAPH
from ..stage5.runner import edit
from ..stage7d.check_session import request
from ..stage7d.long_session import CACHE, apply
from . import firmware, generate, system
from .measure import CHILDREN, COMBINATIONAL

CLOCK = """timing for Mcu {
    clock clk = 10ns
    input gpio_in relative rising(clk) min 0.2ns max 1.1ns
}
"""
ACTIVE = {
    *GRAPH, "Mcu", "CoreFabric", "CoreAxi", "AxiBridge$CLEAR_WORD$1025",
    "Fabric", "AxiInbox", "BusGrant$MODE$1", "AxiApb", "ApbGpio", "ApbPwm",
    "ApbTimer", "ApbUart", "UartTx$DIV$4", "Fifo2$W$8", "ApbSpi", "ApbI2c", "ApbWatchdog",
}
PREFIX = 16


def project(name):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        top = generate.materialize(root, name)
        if top != "Mcu":
            raise ValueError(f"{name}: expected Mcu, got {top}")
        files = {p.name: p.read_text() for p in sorted(root.glob("*.xdl"))}
        base = 0x2000 if name == "moved" else 0x1000
        image, info = firmware.build(root / "firmware", full=name != "basic", io_base=base)
        rows, _ = system.suite(name, image)
        return files, rows, info["elf_sha256"]


def check_timing(name, artifacts):
    paths = artifacts["map"]["paths"]
    timing = artifacts["timing"]
    clock, = timing["clocks"]
    bindings = timing["clock_bindings"]
    expected = {path: unit for path, unit in paths.items()
                if path != "Mcu" and unit not in COMBINATIONAL}
    if (len(paths) != CHILDREN[name] + 1 or clock["port"] != "clk"
            or clock["period_ns"] != "10" or timing["sta"] != "not_run"
            or len(bindings) != CHILDREN[name] - len(COMBINATIONAL)
            or any(b["port"] != "clk" or b["root_port"] != "clk" for b in bindings)
            or {b["instance"]: b["definition"] for b in bindings} != expected):
        raise ValueError(f"{name}: incomplete clock binding or child inventory")
    return len(bindings)


def check_changes(name, previous, reply):
    # Enlarging the GPIO bank changes its caller only. Relocating the window
    # also changes decode, the narrow-read guard and both callers of the guard.
    active = set(system.design(name)[1])
    if previous is None:
        changed = active
    elif previous == "basic":
        changed = {"Mcu", "ApbSpi", "ApbI2c", "ApbWatchdog"}
    elif "moved" in (previous, name):
        word = 2049 if name == "moved" else 1025
        changed = {"Mcu", "CoreFabric", "CoreAxi", "Fabric", f"AxiBridge$CLEAR_WORD${word}"}
    else:
        changed = {"Mcu"}
    if (sorted(reply["rebuilt"]) != sorted(changed)
            or sorted(reply["reused"]) != sorted(active - changed)
            or reply["plan_reused"] is not False or reply["timing_rebound"] is not True):
        raise ValueError(f"{previous} -> {name}: unexpected rebuild {reply['rebuilt']}")


def walk(binary, folder, process):
    files, fingerprints, results = {}, {}, []
    for name in ("basic", "full", "moved", "scale", "scale_plus", "scale", "full"):
        sources, rows, elf = project(name)
        snapshot = sources | {"board.xdlt": CLOCK, "read.jsonl": vectors(rows)}
        apply(folder, files, snapshot)
        files = snapshot
        req = message("Mcu.xdl", files, ["ir", "sv", "v", "map", "timing"])
        # The previous iteration's map must fail before we overwrite it.
        stale = None
        if results:
            stale = invoke(folder, binary, req, "--verify-map", "map", error="E_STALE_MAP")
        reply = request(process, req)
        if reply["ok"] is not True:
            raise ValueError(f"{name} failed: {reply.get('diagnostic')}")
        check_changes(name, results[-1]["config"] if results else None, reply)
        summary = dict(status="ok", engine="interpreter", samples=len(rows), checked=len(rows))
        if len(reply["trace"]) != len(rows) + 1 or reply["trace"][-1] != summary:
            raise ValueError(f"{name}: incomplete firmware replay")
        reference, _ = clean(binary, files, req)
        if normalized(reply) != reference:
            raise ValueError(f"{name}: different fresh and incremental outputs")
        fingerprint = sha256(reference.encode()).hexdigest()
        if fingerprints.setdefault(name, (elf, fingerprint)) != (elf, fingerprint):
            raise ValueError(f"{name}: changed firmware or outputs after restoring configuration")
        if name.startswith("scale") and elf != fingerprints["full"][0]:
            raise ValueError(f"{name}: S topology must use exactly the full firmware")
        artifacts = reply["artifacts"]
        check_files(folder, binary, req, artifacts)
        count = check_timing(name, artifacts)
        results.append(dict(config=name, elf_sha256=elf, samples=len(rows),
                            paths=CHILDREN[name], clock_bindings=count,
                            rebuilt=reply["rebuilt"], reused=reply["reused"],
                            stale=stale, response_sha256=fingerprint))
    return results


def boot(rows, *, gpio=0, extra=False):
    """Only the short edit loop uses a prefix. GPIO has not been touched yet."""
    subset = []
    for n, (pins, after, before) in enumerate(rows[:PREFIX]):
        if after["gpio_out"] or (n and before["gpio_out"]):
            raise ValueError("boot prefix already includes GPIO activity")
        if extra:
            pins = dict(pins, spare=n % 2)
        subset.append((pins, dict(after, gpio_out=gpio), dict(before, gpio_out=gpio) if n else None))
    return vectors(subset)


def workload(files, rows):
    initial = files | {"board.xdlt": CLOCK, "read.jsonl": boot(rows),
                       "Unused.xdl": "module Unused(in x: bit, out y: bit) { drive y = x }\n"}
    yield "initial", initial, ACTIVE
    s = initial | {"Unused.xdl": edit(initial["Unused.xdl"], "= x", "= !x")}
    yield "unrelated", s, set()
    s = s | {"board.xdlt": edit(CLOCK, "max 1.1ns", "max 1.2ns")}
    yield "budget", s, set()
    gpio = edit(s["ApbGpio.xdl"], "reg pins: uint[32] = 0", "reg pins: uint[32] = 42")
    s = s | {"ApbGpio.xdl": gpio, "read.jsonl": boot(rows, gpio=42)}
    yield "shared_reset", s, {"ApbGpio", "Mcu"}
    yield "stale_expected", s | {"read.jsonl": initial["read.jsonl"]}, "E_MISMATCH"
    yield "repair_expected", s, set()
    broken = edit(gpio, "drive gpio_out = pins", "drive gpio_out = missing_pins")
    yield "broken_leaf", s | {"ApbGpio.xdl": broken}, "E_NAME"
    yield "repair_leaf", s, set()
    pwm = edit(s["ApbPwm.xdl"], "reg duty: uint[4] = 0", "reg duty: uint[4] = 2")
    s = s | {"ApbPwm.xdl": pwm}
    yield "private_reset", s, {"ApbPwm", "Mcu"}
    top = edit(s["Mcu.xdl"], "in clk: clock,", "in clk: clock, in spare: bit,")
    s = s | {"Mcu.xdl": top, "read.jsonl": boot(rows, gpio=42, extra=True)}
    yield "interface", s, {"Mcu"}
    yield "restore", initial, {"ApbGpio", "ApbPwm", "Mcu"}


def verify(label, expected, reply):
    if isinstance(expected, str):
        d = reply.get("diagnostic")
        if reply["ok"] is not False or not d or d["code"] != expected:
            raise ValueError(f"{label}: expected {expected}, got {d}")
        if expected == "E_NAME":
            if (d["primary"]["file"] != "ApbGpio.xdl" or d["instance"] != "Mcu.gpio"
                    or d["secondary"]["file"] != "Mcu.xdl"):
                raise ValueError(f"{label}: wrong leaf context {d}")
        else:
            event = d["event"]
            if (reply["trace"] or event["index"] != 1 or event["phase"] != "after"
                    or event["signal"] != "gpio_out" or event["expected"] != 0 or event["actual"] != 42):
                raise ValueError(f"{label}: wrong first divergence {d}")
        return dict(outcome=expected, diagnostic=d)
    if reply["ok"] is not True:
        raise ValueError(f"{label}: {reply.get('diagnostic')}")
    cache = {k: reply[k] for k in CACHE}
    if (sorted(cache["rebuilt"]) != sorted(expected)
            or sorted(cache["reused"]) != sorted(ACTIVE - expected)
            or cache["timing_rebound"] is not (bool(expected) or label == "budget")
            or cache["plan_reused"] is not (not expected)):
        raise ValueError(f"{label}: unexpected dependency invalidation {cache}")
    budget, = reply["artifacts"]["timing"]["io_budgets"]
    limit = "11/10" if label in ("initial", "unrelated", "restore") else "6/5"
    if budget["port"] != "gpio_in" or budget["max_ns"] != limit:
        raise ValueError(f"{label}: stale input budget {budget}")
    summary = dict(status="ok", engine="interpreter", samples=PREFIX, checked=PREFIX)
    if len(reply["trace"]) != PREFIX + 1 or reply["trace"][-1] != summary:
        raise ValueError(f"{label}: incomplete replay")
    return dict(outcome="ok", **cache)


def measure(binary, folder, process, steps):
    files, rows, elf = project("scale")
    commits = [(pre["pc"], pre["rd_data"]) for pins, _, pre in rows[:PREFIX]
               if not pins["rst"] and pre["retire"]]
    if commits != [(0x80000000, 0x1000)]:
        raise ValueError(f"expected only the entry LUI in the boot prefix, got {commits}")
    return dict(measure_steps(binary, folder, process, steps, "Mcu.xdl", workload(files, rows), verify),
                elf_sha256=elf, boot_samples=PREFIX)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--steps", type=int, default=1000)
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    if args.steps < 1 or (args.json.exists() and args.json.samefile(args.compiler)):
        cli.error("require positive steps and an output separate from the compiler")
    report = run_sessions(args.compiler.resolve(strict=True), args.steps, walk, measure)
    args.json.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(report['configurations'])} MCU snapshots, {args.steps} edits, "
          f"{report['session']['expected_errors']} expected faults, all fresh builds matched")


if __name__ == "__main__":
    main()
