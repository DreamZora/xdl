"""Replay single, horizontal and vertical PE designs, including real XDL faults."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage5.runner import edit
from ...stage6a.oracle import _check
from ...stage7a.runner import invoke, success
from ...syntax.verify_rtl import ROOT, run
from ..__main__ import digest
from .hardware import PAIRS, TARGETS, run_hardware
from .oracle import INPUTS, SEED, vectors
from .upstream import run_upstream

EXAMPLES = ROOT / "examples" / "tiny_tpu"
# Each edit changes the selected top only. First bad event, output and unsigned bits.
FAULTS = {
    "new_weight": ("Pe", "b = weight)", "b = load_weight ? weight_in : weight)",
                   (4, "psum_out", 11, 5)),
    "zero_extend": ("Pe", "bit_at(mul.product, 15)", "bit_at(mul.product, 15) & 0",
                    (6, "psum_out", 0xffffffff, 65535)),
    "stale_activation": ("Pe", "a = act_in", "a = activation",
                         (6, "psum_out", 0xffffffff, 1)),
    "wrong_column": ("PeRow", "load_weight = load1", "load_weight = load0",
                     (4, "dbg_weight1", 0, 254)),
    "bypass_left": ("PeRow", "act_in = left.act_out", "act_in = act_in",
                    (4, "act_out1", 0, 3)),
    "bypass_upper": ("PeColumn", "psum_in = upper.psum_out", "psum_in = psum_in",
                     (4, "psum_out1", 0, 11)),
}


def project(folder, compiler, top, mutation):
    libs = ["Mul8.xdl"] if top == "Pe" else ["Pe.xdl", "Mul8.xdl"]
    command = [compiler, f"{top}.xdl"]
    for name in libs:
        command += ["--lib", name]
    for name in [command[1], *libs]:
        path = EXAMPLES / name if name != "Mul8.xdl" else EXAMPLES.parent / "mac" / name
        text = path.read_text()
        if mutation and name == command[1]:
            text = edit(text, *mutation)
        (folder / name).write_text(text)
    return command


def interpret(work, command, rows, fault):
    text = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
    (work / "events.jsonl").write_text(text)
    proc = invoke(work, command, "--events", "events.jsonl", "--batch-size", "7")
    lines = proc.stdout.splitlines()
    if fault:
        event, pin, want, got = fault
        detail = f"E_MISMATCH: event {event} signal={pin} expected={want} actual={got} inputs="
        if (proc.returncode != 1 or len(lines) != event - 1 or detail not in proc.stderr
                or not proc.stderr.startswith(command[1] + ":")):
            raise ValueError(f"expected {detail}, got {proc.stderr}")
        _check(proc.stderr.split(detail)[1].split(" in ")[0], rows[event-1]["inputs"], "first fault")
    else:
        success(proc)
        if len(lines) != len(rows) + 1:
            raise ValueError("missing or extra events")
        _check(lines.pop(), dict(events=len(rows), checked=len(rows),
                                 status="ok", engine="interpreter"), "completion")
    for i, line in enumerate(lines, 1):
        _check(line, dict(event=i, after=rows[i-1]["expect"]), f"event {i}")
    return dict(vectors_sha256=sha256(text.encode()).hexdigest(), matched=len(lines),
                trace_sha256=sha256(proc.stdout.encode()).hexdigest())


def check_map(work, command, top, hardware):
    mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
    paths = {"Pe": "Pe", "Pe.mul": "Mul8"}
    if top in PAIRS:
        paths = {top: top}
        for name in PAIRS[top]:
            paths[f"{top}.{name}"] = "Pe"
            paths[f"{top}.{name}.mul"] = "Mul8"
        name, pin, expected = {"PeRow": ("right", "act_in", "left.act_out"),
                               "PeColumn": ("lower", "psum_in", "upper.psum_out")}[top]
        actual = mapping["definitions"][top]["instances"][name]["pins"][pin]
        if actual["references"] != [expected]:
            raise ValueError(f"incorrect source for {top}.{name}.{pin}")
    sources = {f"{module}.xdl": digest(work / f"{module}.xdl") for module in paths.values()}
    if mapping["paths"] != paths or mapping["sources"] != sources:
        raise ValueError(f"{top}: missing instance or stale source")
    for target in TARGETS:
        if mapping["outputs"][target]["sha256"] != hardware[target]["sha256"]:
            raise ValueError(f"{top}: stale {target} mapping")
    pe = mapping["definitions"]["Pe"]["signals"]
    source = (work / "Pe.xdl").read_text().splitlines()
    drivers = {}
    for reg in ("activation", "result", "weight"):
        update = pe[reg]["drivers"]["next"]
        line = update["source"]["line"]
        if not source[line-1].strip().startswith(f"next {reg} = "):
            raise ValueError(f"wrong source for Pe.{reg}")
        drivers[reg] = dict(xdl=line, **{t: update[t]["line"] for t in TARGETS})
    return dict(paths=paths, sources=sources, next_lines=drivers)


def engine_boundary(binary):
    # A build without LLVM would reject every request. Prove the positive
    # control first using a clocked synchronous design on this same binary.
    blink = ROOT / "examples" / "blink"
    demo = [binary, blink / "next.xdl", "-P", "CLK_HZ=18", "-P", "BLINK_HZ=3"]
    with TemporaryDirectory() as temp:
        work = Path(temp)
        lines = success(invoke(work, demo, "--sim", blink / "short.jsonl", "--engine", "orc")).splitlines()
        _check(lines[-1], dict(checked=5, engine="orc", samples=5, status="ok"), "ORC control")
        for top in INPUTS:
            command = project(work, binary, top, None)
            rows = vectors(top, quick=True)
            (work / "pins").write_text("".join(json.dumps(row) + "\n" for row in rows))
            for engine, flag in (("orc", "--events"), ("orc", "--sim"), ("interpreter", "--sim")):
                result = invoke(work, command, flag, "pins", "--engine", engine)
                if result.returncode != 1 or result.stdout or "E_TARGET:" not in result.stderr:
                    raise ValueError(f"{top}: expected {engine} to reject {flag}: {result.stderr}")
    return dict(compiler=digest(binary), blink_samples=5, rejected_per_top=3)


def replay(binary, top, quick, name=None):
    rows = list(vectors(top, quick))
    mutation, fault = None, None
    if name:
        _, before, after, fault = FAULTS[name]
        mutation = before, after
    with TemporaryDirectory() as temp:
        work = Path(temp)
        command = project(work, binary, top, mutation)
        interpreter = interpret(work, command, rows, fault)
        hardware = run_hardware(work, command, top, rows, fault)
        if len({stats[phase]["trace_sha256"] for stats in hardware.values()
                for phase in ("raw", "mapped")}) != 1:
            raise ValueError(f"{top}: inconsistent hardware traces")
        if fault:
            return dict(top=top, first_difference=fault, interpreter=interpreter,
                        outputs={target: obj["sha256"] for target, obj in hardware.items()})
        return dict(events=len(rows), interpreter=interpreter, hardware=hardware,
                    mapping=check_map(work, command, top, hardware))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--upstream", type=Path, help="pinned tiny-tpu checkout for Verilator")
    choice.add_argument("--local", action="store_true", help="skip the upstream comparison")
    parser.add_argument("--quick", action="store_true", help="use only the directed prefix")
    parser.add_argument("--orc", type=Path, help="also check the LLVM-enabled binary and its limits")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    jit = args.orc.resolve(strict=True) if args.orc else None
    if args.json and args.json.resolve() in (binary, jit):
        parser.error("choose a separate report path")
    report = dict(compiler=digest(binary), seed=SEED, quick=args.quick,
                  upstream=None, cases={}, faults={})
    report["tools"] = [run(ROOT, tool, flag).splitlines()[0] for tool, flag in
                       ((binary, "--version"), ("iverilog", "-V"), ("yosys", "-V"))]
    report["engine_boundary"] = engine_boundary(jit) if jit else None
    if args.upstream:
        report["upstream"] = run_upstream(args.upstream, args.quick)
        if digest(EXAMPLES / "LICENSE.tiny-tpu") != report["upstream"]["upstream_sha256"]["LICENSE"]:
            raise ValueError("license differs from pinned checkout")
        print("upstream", report["upstream"]["revision"], report["upstream"]["verilator"])
    else:
        print("upstream comparison not run")
    for top in INPUTS:
        case = report["cases"][top] = replay(binary, top, args.quick)
        if args.upstream and report["upstream"]["cases"][top]["events"] != case["events"]:
            raise ValueError(f"upstream and XDL event counts disagree for {top}")
        print(top, case["events"], "events matched on the interpreter and eight hardware paths")
    # The first deviation in every mutation is inside the directed prefix.
    for name, (top, *_) in FAULTS.items():
        fault = report["faults"][name] = replay(binary, top, True, name)
        print(name, *fault["first_difference"])
    if digest(binary) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
