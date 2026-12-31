"""Time writes through complete SV or diagnostic responses over --session.

Cold includes starting a new compiler process. Warm keeps one process per case.
Both timers include save + close (no fsync), request, transport and JSON decoding.
Teardown, comparisons and the extra Verilog/IR checks are outside both timers.
"""
import argparse
from contextlib import closing
import csv
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..hierarchy_probe.rig import GRAPH
from ..stage5.runner import edit
from ..stage7a.session import definitions, request
from ..stage7c.session import FIFO, HIERARCHY
from .cases import SUITES, workloads
from .measure import digest


FIELDS = ("case", "edit", "round", "first", "cold_ns", "warm_ns",
          "cold_rebuilt", "warm_rebuilt", "outcome")
# Invert one top-level bit. Then misspell that reference and restore it.
BITS = {"counter": ("next count = ", "clear"),
        "adder65": ("let total = ", "cin"),
        "fifo2": ("let push = ", "valid_in"),
        "pair": ("run = ", "en_a"),
        "uart": ("drive tx = ", "line"),
        "rig": ("drive ta = ", "p.tx_x"),
        "pipe": ("drive ready_in = ", "a.ready_in"),
        "round_robin": ("drive source_b = ", "grant.source_b"),
        "alu32": ("let sign1 = ", "arith"),
        "mac2": ("load = ", "load0")}
LEAF = {"pair": "Counter", "rig": "Counter", "uart": "Fifo2",
        "pipe": "Fifo2", "round_robin": "Fifo2", "mac2": "Mul8"}


def inventory(case):
    if case.name == "pair":
        return definitions(case.params["W"])
    if case.name == "uart":
        return set(HIERARCHY)
    if case.name == "rig":
        return set(GRAPH)
    if case.name == "pipe":
        return {case.top, FIFO}
    if case.name == "round_robin":
        return {case.top, FIFO, "Grant", f"UartTx$DIV${case.params['DIV']}"}
    if case.name == "mac2":
        return {case.top, "Mac1", "Mul8"}
    return {case.top}


def declaration(text):
    # Alu32 and the MAC sources include comments ahead of their module.
    match, = re.finditer(r"^module (\w+)", text, re.MULTILINE)
    return match.group(1), text.count("\n", 0, match.start()) + 1


def changes(case, sources):
    top = next(iter(sources))
    original = sources[top]
    leaf = LEAF.get(case.name, case.top)
    path, = (p for p, text in sources.items() if declaration(text)[0] == leaf)
    moved = "// move source location\n" + sources[path]
    affected = inventory(case)
    if case.name == "rig":
        affected = {"Rig", "Dual", "Monitor", "Counter$W$8", "Counter$W$16",
                    "Sender$DIV$3", "Sender$DIV$8"}
    if case.name == "round_robin":
        # The input queues and UART share Fifo2. The arbiter is independent.
        affected.remove("Grant")
    prefix, bit = BITS[case.name]
    text = moved if path == top else original
    body = edit(text, prefix + bit, prefix + "!" + bit)
    broken = edit(body, prefix + "!" + bit, prefix + "!missing_pin")
    return (("unchanged", top, original, set()), ("comment", path, moved, affected),
            ("body", top, body, {case.top}), ("error", top, broken, None),
            ("repair", top, body, set()))


def check(reply, case, rebuilt, path=None, text=None):
    if rebuilt is None:
        prefix, _ = text.split("missing_pin")
        line = prefix.count("\n") + 1
        column = len(prefix.rsplit("\n", 1)[-1]) + 1
        marker = f"{path}:{line}:{column}: E_NAME:"
        if (reply.get("ok") is not False or set(reply) != {"ok", "error"}
                or marker not in reply["error"] or "missing_pin" not in reply["error"]):
            raise ValueError(f"expected {marker} missing_pin, got {reply}")
        return
    if (reply.get("ok") is not True or reply.get("top") != case.top
            or not reply.get("sv") or "error" in reply):
        raise ValueError(f"{case.name}: missing SV or unexpected failure {reply.get('error')}")
    for key, expected in (("rebuilt", rebuilt), ("reused", inventory(case) - rebuilt)):
        if sorted(reply[key]) != sorted(expected):
            raise ValueError(f"{case.name} {key}: expected {sorted(expected)}, got {reply[key]}")


def launch(work, command):
    return subprocess.Popen(command, cwd=work, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def finish(process, code):
    streams = process.communicate(timeout=15)
    if process.returncode != code or any(streams):
        raise ValueError(f"unexpected session exit {process.returncode}: {streams}")


def observe(process, case, extras):
    reply = request(process, case.params, "sv")
    stop = perf_counter_ns()
    artifacts = [reply.get("sv"), reply.get("error")]
    if extras and reply["ok"]:
        for mode in ("v", "ir"):
            extra = request(process, case.params, mode)
            if extra.get("ok") is not True or not extra.get(mode) or extra["rebuilt"]:
                raise ValueError(f"{case.name}: failed to reuse definitions for {mode}")
            # Python considers True equal to 1, even deep in nested IR.
            artifacts.append(json.dumps(extra[mode], sort_keys=True) if mode == "ir" else extra[mode])
    return stop, reply, artifacts


def compare(label, path, previous, cold, warm, text=None):
    if cold != warm:
        raise ValueError(f"{path} {label}: cold/warm divergence")
    if label == "error":
        return previous
    current = warm[0]
    if label == "comment" and (text is None or f"xumi:{path}:{declaration(text)[1]}:8" not in current):
        raise ValueError(f"{path}: stale source location")
    if (current != previous) != (label in ("comment", "body")):
        raise ValueError(f"{path} {label}: stale RTL or unstable recovery")
    return current


def samples(work, command, process, case, sources, rounds):
    active = inventory(case)
    sequence = changes(case, sources)
    # Restoring a full round invalidates the moved leaf and all callers,
    # including the edited top. The first build starts from an empty cache.
    restore = next(changed for label, _, _, changed in sequence if label == "comment")
    for number in range(1, rounds + 1):
        for path, text in sources.items():
            (work / path).write_text(text)
        base = request(process, case.params, "sv")
        check(base, case, active if number == 1 else restore)
        previous = base["sv"]
        for index, (label, path, text, rebuilt) in enumerate(sequence):
            first = ("cold", "warm")[(number + index) % 2]
            order = (first, "cold" if first == "warm" else "warm")
            elapsed, results = {}, {}
            for mode in order:
                start = perf_counter_ns()
                (work / path).write_text(text)
                if mode == "cold":
                    with launch(work, command) as fresh:
                        try:
                            stop, reply, artifacts = observe(fresh, case, number == 1)
                            finish(fresh, int(rebuilt is None))
                        finally:
                            if fresh.poll() is None:
                                fresh.kill()
                    expected = None if rebuilt is None else active
                else:
                    stop, reply, artifacts = observe(process, case, number == 1)
                    expected = rebuilt
                elapsed[mode] = stop - start
                check(reply, case, expected, path, text)
                results[mode] = artifacts
            previous = compare(label, path, previous, text=text, **results)
            yield (case.name, label, number, first, elapsed["cold"], elapsed["warm"],
                   len(active) if rebuilt is not None else "",
                   len(rebuilt) if rebuilt is not None else "",
                   "E_NAME" if rebuilt is None else "sv")


def measure(binary, rounds, suite="base"):
    if rounds < 1:
        raise ValueError("rounds must be positive")
    for case in workloads(suite):
        with TemporaryDirectory() as directory:
            work = Path(directory)
            sources = {Path(p.parent.name) / p.name: p.read_text() for p in case.sources}
            if len(sources) != len(case.sources):
                raise ValueError(f"duplicate fixture path in {case.name}")
            for path in sources:
                (work / path).parent.mkdir(exist_ok=True)
            top, *libs = sources
            command = [binary.resolve(), top, "--session"]
            for path in libs:
                command.extend(("--lib", path))
            with launch(work, command) as process:
                try:
                    yield from samples(work, command, process, case, sources, rounds)
                    finish(process, 1)  # The recovered session still reports the seeded error.
                finally:
                    if process.poll() is None:
                        process.kill()


def paired(baseline, candidate, rounds, suite="base"):
    # Separate projects and sessions keep one compiler's cache and file edits
    # invisible to the other. Cold/warm order already flips on every edit.
    # ABBA balances both build orders within each cold/warm order over four rounds.
    with (closing(measure(baseline, rounds, suite)) as old,
          closing(measure(candidate, rounds, suite)) as new):
        for i in range(len(workloads(suite)) * 5 * rounds):
            candidate_first = i % 4 in (1, 2)
            if candidate_first:
                b, a = next(new), next(old)
            else:
                a, b = next(old), next(new)
            if a[:4] != b[:4] or a[6:] != b[6:]:
                raise ValueError(f"edit inventory or rebuild changed: {a}, {b}")
            yield (*b, "candidate" if candidate_first else "baseline", *a[4:6])
        if next(old, None) is not None or next(new, None) is not None:
            raise ValueError("extra edit")


def paired_identity(baseline, candidate, rounds, suite="base"):
    sources = {str(p.relative_to(Path.cwd())): digest(p)
               for c in workloads(suite) for p in c.sources}
    meta = dict(baseline=digest(baseline), candidate=digest(candidate), rounds=rounds, sources=sources)
    if suite != "base":
        meta["suite"] = suite
    return meta


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--suite", choices=SUITES, default="base")
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--baseline", type=Path, help="interleave with a second compiler")
    cli.add_argument("--rounds", type=int, help="default 101, or 404 with --baseline")
    cli.add_argument("--csv", required=True, type=Path)
    args = cli.parse_args()
    if args.rounds is None:
        args.rounds = 404 if args.baseline else 101
    targets = [args.csv]
    fields = FIELDS
    if args.baseline:
        if args.csv.suffix != ".csv" or args.rounds < 1 or args.rounds % 4:
            cli.error("paired edits require a .csv path and a positive multiple of four rounds")
        targets.append(args.csv.with_suffix(".json"))
    for path in targets:
        if path.exists() and any(path.samefile(p) for p in (args.compiler, args.baseline) if p):
            cli.error("output would overwrite compiler")
    if args.baseline:
        fields += ("first_build", "baseline_cold_ns", "baseline_warm_ns")
        meta = paired_identity(args.baseline, args.compiler, args.rounds, args.suite)
        rows = list(paired(args.baseline, args.compiler, args.rounds, args.suite))
        if meta != paired_identity(args.baseline, args.compiler, args.rounds, args.suite):
            raise ValueError("compiler or sources changed during paired edits")
    else:
        rows = list(measure(args.compiler, args.rounds, args.suite))
    with args.csv.open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)
    if args.baseline:
        meta["csv_sha256"] = digest(args.csv)
        targets[1].write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    print(f"{len(rows)} checked pairs")


if __name__ == "__main__":
    main()
