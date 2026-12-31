"""Check F15/F17 against the unmodified baseline and independent numerical oracles."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..conv.quant import __main__ as quant
from ..ram_defined import hardware as defined_hardware, log as defined_log, ram as defined_ram
from ..round2.names import runner as names
from ..round2.widths.hardware import checksum, ram_source, ram_vectors, inspect_unwritten
from ..round3.scaling import ports, oracle
from ..round3.scaling.execute import files_for, project
from ..round3.scaling.hardware import replay
from ..stage5.runner import edit
from ..stage6a.oracle import _check
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.hardware.runner import replay as replay_ram, synthesize
from ..stage8b.simulation import trace
from ..stage8b.storage.oracle import Case
from .front import types, reserved


def artifacts(work, args, command, typed):
    """Check original bytes before relying on the new compiler for replays."""
    outputs = {}
    for target in ("ir", "netmap", *quant.TARGETS):
        result = success(invoke(work, [args.candidate, *command], "--emit", target))
        if not typed:
            for other in (args.baseline, args.compiler):
                if result != success(invoke(work, [other, *command], "--emit", target)):
                    raise ValueError(f"{other}: {command} changed its {target} output")
        outputs[target] = result
    return outputs


def memory_events(work, args, command, rows, widths):
    (work / "events.jsonl").write_text(trace.stimuli(rows))
    result = success(invoke(work, [args.candidate, *command], "--events", "events.jsonl",
                            "--known-bits", "--batch-size", "128"))
    first = trace.compare(rows, widths, result)
    if first:
        raise ValueError(f"{command}: {first}")
    if args.orc:
        (work / "samples.jsonl").write_text(trace.samples(rows))
        fail = invoke(work, [args.orc, *command], "--sim", "samples.jsonl", "--engine", "orc")
        if fail.returncode != 1 or fail.stdout or "E_TARGET:" not in fail.stderr or "memory" not in fail.stderr:
            raise ValueError(f"expected ORC memory refusal, got {fail.stderr[:200]}")
    return checksum(result)


def memories(work, args, typed):
    results = {}
    for width, high, primed in [(8, 128, False), (9, 128, False), (9, 128, True), (9, 384, False)]:
        case = Case("read_old", width, 3)
        command = ["input.xum", "-P", f"W={width}", "-P", "D=3"]
        if args.historical_unwritten:
            rows = ram_vectors(case, high, primed)
            source = ram_source(case, "local" if typed else "current", high)
        else:
            rows = list(defined_ram.defined_rows(case, high, primed))
            source = defined_ram.source(typed, high, primed)
            command += defined_ram.images(work, primed)
        (work / "input.xum").write_text(source)
        output = artifacts(work, args, command, typed)
        info = dict(samples=len(rows), source=checksum(source), outputs={t: checksum(v) for t, v in output.items()},
                    trace=memory_events(work, args, command, rows, case.ports[1]))
        if not args.quick:
            info["hardware"] = {}
            for target in quant.TARGETS:
                if args.historical_unwritten:
                    raw, cost = synthesize(work, case, target, output[target])
                else:
                    initial = None if primed else [0] * case.depth
                    raw, cost = defined_hardware.synthesize(work, case, target, output[target], initial)
                if args.historical_unwritten and width == 9 and high == 128 and not primed:
                    # Preserve the exact F19 counterexample, including its end.
                    cost["unwritten_differences"] = inspect_unwritten(work, case, rows, raw)
                else:
                    replay_ram(work, case, rows, raw, None)
                info["hardware"][target] = cost
        results[f"W{width}/{high}/primed={primed}"] = info
    return results


def quantizer(work, args, typed):
    rows = [(v, 4) for v in (-129, -128, 0, 10879, 10880)] if args.quick else list(quant.inputs())
    (work / quant.SPEC.name).write_bytes(quant.SPEC.read_bytes())
    quant.prepare(work, rows)
    source = quant.SOURCE.read_text()
    if typed:
        source = edit(source, "let zero = wide & 0", "let zero: uint[34] = 0")
    (work / quant.SOURCE.name).write_text(source)
    output = artifacts(work, args, [quant.SOURCE.name], typed)
    quant.simulate(work, args.candidate, "interpreter", rows, None)
    if args.orc:
        quant.simulate(work, args.orc, "orc", rows, None)
    info = dict(samples=len(rows), source=checksum(source), vectors=digest(work / "vectors.jsonl"),
                nodes=len(json.loads(output["ir"])["nodes"]), outputs={t: checksum(v) for t, v in output.items()})
    if not args.quick:
        info["hardware"] = {t: quant.hardware(work, args.candidate, t, rows, None) for t in quant.TARGETS}
    return info


def scaling(work, args, typed, width, log):
    files = files_for("typed" if typed else "explicit", width, log)
    guarded = log and not args.historical_unwritten
    if guarded:
        files["ScaleLog.xum"] = defined_log.source()
    command = project(work, files, width)
    if guarded:
        command += defined_log.images(work)
    io = ports(width, log)
    output = artifacts(work, args, command, typed)
    logged = defined_log.rows if guarded else oracle.logged
    rows = list(logged(args.quick) if log else oracle.strip(width, args.quick))
    info = dict(samples=len(rows), sources={f: checksum(s) for f, s in files.items()},
                outputs={t: checksum(v) for t, v in output.items()})
    if log:
        info["trace"] = memory_events(work, args, command, rows, io.outputs)
    else:
        (work / "samples.jsonl").write_text(trace.samples(rows))
        for engine, binary in [("interpreter", args.candidate), ("orc", args.orc)]:
            if not binary:
                continue
            result = success(invoke(work, [binary, *command], "--sim", "samples.jsonl", "--engine",
                                    engine, "--batch-size", "128"))
            lines = result.splitlines()
            _check(lines.pop(), dict(samples=len(rows), checked=0, status="ok", engine=engine), "completion")
            for i, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
                _check(line, dict(sample=i, before=row["before"], after=row["after"]), f"{engine} sample {i}")
            info[engine] = checksum(result)
    if guarded and not args.quick:
        info["hardware"] = {}
        for target in quant.TARGETS:
            raw, cost = defined_hardware.synthesize(work, defined_log.case(), target, output[target], [0] * 16)
            defined_hardware.replay_log(work, rows, raw)
            info["hardware"][target] = cost
    elif not args.quick:
        info["hardware"] = replay(work, io, rows, output)
    return info


def main():
    parser = ArgumentParser(description=__doc__)
    for flag in ("baseline", "compiler", "candidate", "orc"):
        parser.add_argument("--" + flag, type=lambda p: Path(p).resolve(strict=True), required=flag != "orc")
    parser.add_argument("--quick", action="store_true", help="reduce vectors and skip synthesis and hardware replay")
    parser.add_argument("--historical-unwritten", action="store_true",
                        help="reproduce the archived 12c uninitialized RAM counterexample")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    paths = {k: v for k, v in vars(args).items() if isinstance(v, Path) and k != "json"}
    if args.json and args.json.resolve() in paths.values():
        parser.error("choose a different report path")
    report = dict(quick=args.quick, compilers={k: digest(v) for k, v in paths.items()})
    if not args.historical_unwritten:
        report["ram_contract"] = "zero-image-or-primed, visible-after-first-read"
    if not args.quick:
        report["tools"] = dict(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    with TemporaryDirectory(prefix="xumi-f15-") as tmp:
        work = Path(tmp)
        report["types"] = types(work, args)
        report["reserved"] = reserved(work, args)
        report["channels"] = {}
        for key in ("storage/event", "storage/async_fifo"):
            (work / "input.xum").write_text(names.load(key))
            output = artifacts(work, args, ["input.xum"], False)
            report["channels"][key] = {t: checksum(v) for t, v in output.items()}
        for style in ("explicit", "typed"):
            typed = style == "typed"
            report[style] = dict(quant=quantizer(work, args, typed), ram=memories(work, args, typed),
                                 strip4=scaling(work, args, typed, 4, False),
                                 strip5=scaling(work, args, typed, 5, False),
                                 log=scaling(work, args, typed, 4, True))
    if report["compilers"] != {k: digest(v) for k, v in paths.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{len(report['types'])} type checks, {len(report['reserved'])} name checks, 2 channels, "
          f"2 styles across Quant, RAM, Strip and ScaleLog. ORC={bool(args.orc)}, hardware={not args.quick}")


if __name__ == "__main__":
    main()
