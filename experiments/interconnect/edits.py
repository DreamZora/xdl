"""Check configuration changes and measure a long, single-process S session.

Linux. One fresh V1 process per distinct snapshot, including intentional faults.
The warm timer includes writing changed files, sending the request, reading and
decoding the complete reply. Comparison and /proc sampling are outside it.
The clean timer includes startup but writing the fresh tree is outside it.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from ..stage7d.interactive import percentiles
from ..stage7d.long_session import CACHE, apply, encode, memory
from ..stage7d.measure import digest, version
from .generate import materialize
from .model import MASTER, Fabric

CLOCK = """timing for BankFabric {
    clock clk = 10ns
    input m0_arvalid relative rising(clk) min 0.2ns max 1.1ns
}
"""
ACTIVE = {"AxiDevice", "Bank", "AxiInbox", "BusGrant$MODE$1", "Fabric", "BankFabric"}
LEAF = {"AxiDevice", "Bank", "BankFabric"}
ARBITER = {"BusGrant$MODE$1", "Fabric", "BankFabric"}


def reads(value=0, first=0, extra=False, banks=(0, 47), count=48):
    """Simultaneous reads with no target or reply stalls."""
    # Both requests enter their slots at 2. Each mapped request costs grant,
    # AR, target R and upstream R. A miss needs only grant and upstream R.
    due = {}
    edge = 2
    for i in (first, 1 - first):
        edge += 4 if banks[i] < count else 2
        due[i] = edge
    rows = []
    last = None
    for edge in range(1, 11):
        pins = {"rst": int(edge == 1)}
        after = {}
        if extra:
            pins["spare"] = edge % 2
        for i, bank in enumerate(banks):
            inputs = dict.fromkeys(MASTER, 0)
            inputs.update(arvalid=int(edge == 2), araddr=0x1000 + 16 * bank, rready=1)
            valid = edge == due[i] - 1
            outputs = dict(awready=1, wready=1, bvalid=0, bresp=0,
                           arready=int(edge < 2 or edge >= due[i]), rvalid=int(valid),
                           rresp=3 if valid and bank >= count else 0,
                           rdata=value if valid and bank < count else 0)
            pins.update({f"m{i}_{k}": v for k, v in inputs.items()})
            after.update({f"m{i}_{k}": v for k, v in outputs.items()})
        rows.append((pins, after, last))
        last = after
    return rows


def vectors(rows):
    return vectors_text(SimpleNamespace(vectors=rows))


def workload(files):
    """One build and ten edits. Restore exactly the starting files at the end."""
    initial = files | {"board.xdlt": CLOCK, "read.jsonl": vectors(reads()),
                       "Unused.xdl": "module Unused(in x: bit, out y: bit) { drive y = x }\n"}
    yield "initial", initial, ACTIVE
    s = initial | {"Unused.xdl": edit(initial["Unused.xdl"], "= x", "= !x")}
    yield "unrelated", s, set()
    s = s | {"board.xdlt": edit(CLOCK, "max 1.1ns", "max 1.2ns")}
    yield "budget", s, set()
    device = edit(s["AxiDevice.xdl"], "reg data: uint[32] = 0", "reg data: uint[32] = 42")
    old = s["read.jsonl"]
    s = s | {"AxiDevice.xdl": device, "read.jsonl": vectors(reads(42))}
    yield "shared_reset", s, LEAF
    yield "stale_expected", s | {"read.jsonl": old}, "E_MISMATCH"
    yield "repair_expected", s, set()
    broken = edit(device, "drive image = data", "drive image = missing_data")
    yield "broken_leaf", s | {"AxiDevice.xdl": broken}, "E_NAME"
    yield "repair_leaf", s, set()
    grant = edit(s["BusGrant.xdl"], "reg prefer1: bit = 0", "reg prefer1: bit = 1")
    s = s | {"BusGrant.xdl": grant, "read.jsonl": vectors(reads(42, first=1))}
    yield "arbiter", s, ARBITER
    top = edit(s["BankFabric.xdl"], "in clk: clock,", "in clk: clock, in spare: bit,")
    s = s | {"BankFabric.xdl": top, "read.jsonl": vectors(reads(42, first=1, extra=True))}
    yield "interface", s, {"BankFabric"}
    yield "restore", initial, LEAF | ARBITER


def project(name):
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        top = materialize(folder, name)
        return top + ".xdl", {p.name: p.read_text() for p in sorted(folder.glob("*.xdl"))}


def message(top, files, emit):
    suffix = Path(top).suffix
    libs = sorted(f for f in files if f.endswith(suffix) and f != top)
    timing = sorted(f for f in files if f.endswith(suffix + "t"))
    return dict(version=1, top=top, libs=libs, emit=emit, timing=timing, sim="read.jsonl")


def clean(binary, files, req):
    # Write a completely new tree to catch stale paths and undeclared inputs.
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        apply(folder, {}, files)
        start = perf_counter_ns()
        with launch(folder, [binary, "--session-v1"]) as p:
            try:
                reply = request(p, req)
                ns = perf_counter_ns() - start
                finish(p, int(not reply["ok"]))
            finally:
                if p.poll() is None:
                    p.kill()
    return normalized(reply), ns


def normalized(reply):
    # Retain the full artifacts, diagnostic locations and trace prefix. Ignore
    # only the four fields that describe the lifetime of this particular process.
    return encode({k: v for k, v in reply.items() if k not in CACHE})


def configs():
    for name in ("single", "dual", "fixed", "moved", "dual", "banks47", "banks48",
                 "banks49", "banks48", "single"):
        top, files = project(name)
        if name.startswith("banks"):
            # Each added bank must turn exactly one DECERR into OKAY.
            rows = reads(banks=(47, 48), count=int(name.removeprefix("banks")))
        else:
            windows = [(0x80000000, 256), (0x80000100, 256)] if name != "single" else []
            windows.append((0x2000 if name == "moved" else 0x1000, 16))
            bus = Fabric(1 if name == "single" else 2, windows,
                         "fixed" if name == "fixed" else "rr")
            rows = []
            response = [0] * len(windows)
            for edge in range(1, 16):
                pins = dict.fromkeys(bus.inputs, 0)
                pins.update(rst=int(edge == 1), m0_arvalid=int(edge in (2, 9)),
                            m0_araddr=0x1000 if edge < 9 else 0x2000, m0_rready=1)
                for i in range(len(windows)):
                    pins[f"s{i}_arready"] = 1
                    pins[f"s{i}_rvalid"] = response[i]
                    pins[f"s{i}_rdata"] = 100 + i
                rows.append(bus.step(pins))
                # Targets accept each AR immediately and reply one cycle later.
                response = [rows[-1][2][f"s{i}_arvalid"] for i in range(len(windows))]
        files["read.jsonl"] = vectors(rows)
        yield name, files, message(top, files, ["ir", "sv", "v", "map", "timing"])


def walk(binary, folder, process):
    previous, seen, results = {}, {}, []
    for name, files, req in configs():
        apply(folder, previous, files)
        previous = files
        reply = request(process, req)
        reference, _ = clean(binary, files, req)
        if reply["ok"] is not True or normalized(reply) != reference:
            raise ValueError(f"{name} config change or recovery failed: {reply.get('diagnostic')}")
        fingerprint = sha256(reference.encode()).hexdigest()
        if seen.setdefault(name, fingerprint) != fingerprint:
            raise ValueError(f"{name}: result changed after restoring configuration")
        results.append(dict(config=name, rebuilt=reply["rebuilt"], reused=reply["reused"],
                            paths=len(reply["artifacts"]["map"]["paths"]) - 1,
                            response_sha256=fingerprint))
    return results


def verify(label, expected, reply):
    if isinstance(expected, str):
        d = reply.get("diagnostic")
        if reply["ok"] is not False or not d or d["code"] != expected:
            raise ValueError(f"{label}: expected {expected}, got {d}")
        if expected == "E_NAME":
            if d["primary"]["file"] != "AxiDevice.xdl" or d["instance"] != "BankFabric.b0.device":
                raise ValueError(f"{label}: missing leaf context {d}")
        else:
            event = d["event"]
            if (len(reply["trace"]) != 4 or event["index"] != 5 or event["phase"] != "after"
                    or event["signal"] != "m0_rdata" or event["expected"] != 0 or event["actual"] != 42):
                raise ValueError(f"{label}: wrong first deviation {d}")
        return dict(outcome=expected, diagnostic=d)
    if reply["ok"] is not True:
        raise ValueError(f"{label}: unexpected failure {reply.get('diagnostic')}")
    cache = {k: reply[k] for k in CACHE}
    if (sorted(cache["rebuilt"]) != sorted(expected)
            or sorted(cache["reused"]) != sorted(ACTIVE - expected)
            or cache["timing_rebound"] is not (bool(expected) or label == "budget")
            or cache["plan_reused"] is not (not expected)):
        raise ValueError(f"{label}: invalid cache result {cache}")
    summary = dict(status="ok", engine="interpreter", samples=10, checked=10)
    if len(reply["trace"]) != 11 or reply["trace"][-1] != summary:
        raise ValueError(f"{label}: incomplete replay")
    return dict(outcome="ok", **cache)


def measure(binary, folder, process, steps):
    top, sources = project("banks48")
    return measure_steps(binary, folder, process, steps, top, workload(sources), verify)


def measure_steps(binary, folder, process, steps, top, schedule, check):
    """Time repeated edits to one project and compare each reply to a clean build."""
    initial, *cycle = schedule
    req = message(top, initial[1], ["sv", "v", "timing"])
    previous, references, checks, rss, times = {}, {}, {}, [], []
    rebuilt = reused = faults = peak = 0
    for i in range(steps + 1):
        label, files, expected = initial if not i else cycle[(i - 1) % len(cycle)]
        snapshot = sha256(encode([req, files]).encode()).hexdigest()
        if snapshot not in references:
            references[snapshot] = clean(binary, files, req)
        reference, cold_ns = references[snapshot]
        start = perf_counter_ns()
        apply(folder, previous, files)
        reply = request(process, req)
        times.append(perf_counter_ns() - start)
        previous = files
        checked = check(label, expected, reply)
        if normalized(reply) != reference:
            raise ValueError(f"edit {i} {label}: different warm and clean replies")
        if label not in checks:
            checks[label] = dict(checked, snapshot_sha256=snapshot, clean_ns=cold_ns,
                                 response_sha256=sha256(reference.encode()).hexdigest())
        if i:
            rebuilt += len(checked.get("rebuilt", []))
            reused += int(checked.get("plan_reused", False))
            faults += int(checked["outcome"] != "ok")
        # VmHWM can fall between reads on Linux. Preserve the sampled values
        # and the maximum seen across all steps, including between checkpoints.
        status = Path(f"/proc/{process.pid}/status").read_text().splitlines()
        current, high = memory(status, "VmRSS"), memory(status, "VmHWM")
        peak = max(peak, current, high)
        if i % 100 == 0 or i == steps:
            rss.append(dict(step=i, rss_kib=current, hwm_kib=high))
    p50, p95 = percentiles(times[1:])
    return dict(steps=steps, initial_ns=times[0], warm_ns=times[1:], p50_ns=p50, p95_ns=p95,
                rss=rss, peak_sampled_kib=peak, rebuilt=rebuilt, plan_reused=reused,
                expected_errors=faults,
                distinct_snapshots=len(references), schedule=checks)


def run(binary, steps):
    return run_sessions(binary, steps, walk, measure)


def run_sessions(binary, steps, configurations, edits):
    """Use separate persistent processes for the configuration and edit series."""
    identity = digest(binary)
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    result = dict(compiler=identity, version=version(binary, "--version"), processor=cpu,
                  kernel=platform.release(), cpus=sorted(os.sched_getaffinity(0)),
                  python=platform.python_version())
    for name in ("configurations", "session"):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with launch(folder, [binary, "--session-v1"]) as p:
                try:
                    if name == "configurations":
                        result[name] = configurations(binary, folder, p)
                        finish(p, 0)
                    else:
                        result[name] = edits(binary, folder, p, steps)
                        finish(p, int(result[name]["expected_errors"] > 0))
                finally:
                    if p.poll() is None:
                        p.kill()
    if digest(binary) != identity:
        raise ValueError("compiler changed during replay")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--steps", type=int, default=1000)
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    if args.steps < 1 or (args.json.exists() and args.json.samefile(args.compiler)):
        cli.error("require positive steps and an output separate from the compiler")
    report = run(args.compiler.resolve(strict=True), args.steps)
    args.json.write_text(json.dumps(report, indent=2) + "\n")
    s = report["session"]
    print(f"{len(report['configurations'])} configuration snapshots, {s['steps']} edits, "
          f"{s['expected_errors']} expected errors, all warm replies matched clean builds")


if __name__ == "__main__":
    main()
