"""Interleave two controls and one candidate over L0 checks, guards, recovery and reports."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from . import cases
from ..conv.edits.session import memory_kib, session
from ..n4b.scale.native import budget
from ..stage7d.check_session import request
from ..stage7d.measure import digest


def report(data, expected):
    bindings = data["clock_bindings"]
    primary, = data["clocks"]
    if (len(bindings) != len(expected) or data["sta"] != "not_run" or data["level"] != "L0"
            or primary["port"] != "clk" or primary["period_ns"] != "10"):
        raise ValueError("wrong primary clock, binding count or coverage")
    for item, (path, module) in zip(bindings, expected):
        check = item["sources"]
        count = 16 if module == "L0" else 0
        if (item["instance"] != path or item["definition"].split("$")[0] != module
                or item["port"] != "clk" or item["root_port"] != "clk" or len(check) != count):
            raise ValueError(f"first binding difference at {path}: {item}")
        for index, source in enumerate(check):
            if (source["line"] != index+2 or source["period_ns"] != "10"
                    or source["file"] != "all.xdlt" or source["explicit_waveform"] != (index < 15)
                    or (index < 15 and (source["rise_ns"], source["fall_ns"]) != ("0", "5"))
                    or (index == 15 and source["expected_hz"] != "100000000")):
                raise ValueError(f"first source difference at {path}, clause {index+1}: {source}")
    payload = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    return dict(bytes=len(payload), sha256=sha256(payload).hexdigest())


def check(result, kind, name, mode, label, stats, expected):
    if label == "failure":
        d = result["diagnostic"]
        limit = kind == "n4b"
        target = "Fabric" if limit and name != "candidate" else stats["fault"]
        code = "E_LIMIT" if limit else "E_TIMING_CONFLICT"
        at = (d["primary"]["file"], d["primary"]["line"], d["primary"]["column"])
        if (result["ok"] is not False or "artifacts" in result or d["code"] != code
                or at != (("ConvDma.xdl", 64, 14) if limit else ("last.xdlt", 2, 1))
                or d["instance"] != target or (not limit and d["secondary"]["file"] != "clock.xdlt")
                or (limit and name == "candidate" and "65537" not in d["message"])):
            raise ValueError(f"unexpected first failure: {d}")
        return d
    cold = mode == "cold"
    if (result["ok"] is not True or result["timing_rebound"] is not (cold or label == "edit")
            or not (result["rebuilt"] if cold else result["reused"])
            or (result["reused"] if cold else result["rebuilt"])):
        raise ValueError(f"{kind}/{label}: wrong cache or error {result.get('diagnostic')}")
    if label == "report":
        return report(result["artifacts"]["timing"], expected)
    if result["artifacts"]:
        raise ValueError("unexpected artifact on binding-only request")
    return None


def sample(work, binary, warm, update, label, mode):
    msg, text, clk = update
    if label == "report":
        msg = msg | dict(emit=["timing"])
    start = perf_counter_ns()
    (work/msg["top"]).write_text(text)
    (work/"clock.xdlt").write_text(clk)
    with ExitStack() as stack:
        proc = warm if mode == "warm" else stack.enter_context(session(work, binary, label == "failure"))
        result = request(proc, msg)
        elapsed = perf_counter_ns() - start
        peak = memory_kib(proc)["peak"]
    return result, elapsed, peak


def run(work, kind, binaries, rounds, reports):
    updates, expected, stats = cases(work, kind)
    samples, errors, outputs = {}, {}, {}
    with ExitStack() as stack:
        warm = {name: stack.enter_context(session(work, binary, True)) for name, binary in binaries.items()}
        for name, binary in binaries.items():
            reply, _, _ = sample(work, binary, warm[name], updates["base"], "edit", "warm")
            check(reply, kind, name, "cold", "edit", stats, expected)
        # Measure reports last, so their high-water marks cannot leak into
        # the binding, rejection and rollback measurements.
        for i in range(rounds + reports):
            labels = ("edit", "failure", "repair") if i < rounds else ("report",)
            current = "edit" if min(i, rounds-1) % 2 == 0 else "base"
            for j, label in enumerate(labels):
                update = updates["failure"] if label == "failure" else updates[current]
                if label == "failure":
                    update = (update[0], update[1], updates[current][2])
                order = list(binaries)
                shift = i % len(order)
                order = order[shift:] + order[:shift]
                if (i // len(order)) % 2:
                    order.reverse()
                for name in order:
                    for mode in (("warm", "cold") if (i+j) % 2 else ("cold", "warm")):
                        reply, ns, peak = sample(work, binaries[name], warm[name], update, label, mode)
                        start = perf_counter_ns()
                        verified = check(reply, kind, name, mode, label, stats, expected)
                        total = ns + perf_counter_ns() - start
                        if label == "failure":
                            key = name if kind == "n4b" else "all"
                            if errors.setdefault(key, verified) != verified:
                                raise ValueError("unstable diagnostic across runs")
                        if label == "report" and outputs.setdefault(current, verified) != verified:
                            raise ValueError("report changed across binaries or sessions")
                        row = [ns, peak, total] if label == "report" else [ns, peak]
                        samples.setdefault(f"{name}/{mode}/{label}", []).append(row)
                        del reply
            if (i+1) % 20 == 0 or i+1 == rounds:
                print(kind, i+1, flush=True)
    return dict(inputs=stats, diagnostics=errors, timing=outputs, samples=samples)


def summary(result):
    for kind, data in result["cases"].items():
        for label, rows in sorted(data["samples"].items()):
            column = 2 if label.endswith("/report") else 0
            times = sorted(row[column]/1e6 for row in rows)
            print(kind, label, len(rows), round(times[(len(rows)-1)//2], 3),
                  round(times[(len(rows)*95+99)//100-1], 3), max(row[1] for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    if not args.baseline:
        if args.compiler:
            parser.error("provide --baseline to measure a candidate")
        summary(json.loads(args.json.read_text()))
        return
    budget()
    base = args.baseline.resolve(strict=True)
    binaries = dict(base=base, repeat=base)
    if args.compiler:
        binaries["candidate"] = args.compiler.resolve(strict=True)
    if args.json.exists() and any(args.json.samefile(p) for p in binaries.values()):
        parser.error("output would overwrite a compiler")
    result = dict(binaries={k: digest(v) for k, v in binaries.items()},
                  host=platform.platform(), python=platform.python_version(),
                  cpus=sorted(os.sched_getaffinity(0)), cases={})
    rounds, reports = (2, 1) if args.quick else (101, 9)
    for kind in ("deep", "n4b"):
        with TemporaryDirectory() as tmp:
            result["cases"][kind] = run(Path(tmp)/kind, kind, binaries, rounds, reports)
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, sort_keys=True, ensure_ascii=False)+"\n")
    summary(result)


if __name__ == "__main__":
    main()
