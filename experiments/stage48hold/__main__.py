"""Run a sealed shift and mask workload on previously frozen compiler builds."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8a.tracking import FORMATS
from . import FILE, HERE, GROUPS, FAULTS, SEAL, case, checksum, events, fault_at, require, sealed, source
from .hardware import trial


def encode(records):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in records)


def refusal(result, text):
    require(result.returncode == 1 and not result.stdout and text in result.stderr, result.stderr)
    return result.stderr.strip()


def before(work, design, builds, initial):
    g = design.params["G"]
    cycle_rows = [dict(inputs=pins, before=before, expect=after)
                  for pins, after, before in design.vectors]
    cycle_rows[0].pop("before")
    path = work / "cycles.jsonl"
    path.write_text(encode(cycle_rows))
    args = [FILE, "-P", f"G={g}", "--sim", path.name, "--batch-size", "37"]
    (work / FILE).write_bytes((HERE / "first" / FILE).read_bytes())
    for engine, binary in builds.items():
        report = initial["runs"][f"{g}-{engine}"]
        require(report["inputs"] == digest(path) and len(cycle_rows) == report["count"],
                "first trace changed")
        proc = invoke(work, [binary, *args], "--engine", engine)
        refusal(proc, "E_RESET: reset used as data")
        require(proc.stderr == report["error"], "first diagnostic changed")
    exe = builds["interpreter"]
    (work / FILE).write_bytes((HERE / "first/Inline.xum").read_bytes())
    inline = refusal(invoke(work, [exe, *args]), "E_SYNTAX: expected high or low")
    (work / FILE).write_bytes((HERE / FILE).read_bytes())
    implicit = refusal(invoke(work, [exe, *args]), "E_TARGET: interpreter requires")
    (work / "events.jsonl").write_text(encode(events(design)))
    orc = refusal(invoke(work, [builds["orc"], FILE, "-P", f"G={g}"],
                         "--events", "events.jsonl", "--engine", "orc"), "E_TARGET: ORC")
    zero = refusal(invoke(work, [exe, FILE], "-P", "G=0"), "E_PARAM: expected positive G")
    return dict(inline=inline, implicit=implicit, orc=orc, zero=zero)


def replay(work, command, records, fault):
    (work / "events.jsonl").write_text(encode(records))
    result = invoke(work, command, "--events", "events.jsonl", "--batch-size", "37")
    if fault:
        i, _, name, want, got = fault
        needle = f"E_MISMATCH: event {2*i} signal={name} expected={want} actual={got} inputs="
        require(result.returncode == 1 and needle in result.stderr, result.stderr[:500])
        pins, _ = json.JSONDecoder().raw_decode(result.stderr.split(needle)[1])
        require(pins == records[-1]["inputs"], "bad first-fault inputs")
        records = records[:-1]
    else:
        success(result)
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    if not fault:
        require(lines.pop() == dict(engine="interpreter", events=len(records),
                                    checked=len(records), status="ok"), "missing final status")
    for i, (row, sample) in enumerate(zip(lines, records, strict=True), 1):
        require(row == dict(event=i, after=sample["expect"]), f"bad event {i}")
    return dict(trace=checksum(result.stdout.encode()), error=result.stderr.strip())


def run_one(work, design, mode, binary, pool, quick):
    work.mkdir()
    g = design.params["G"]
    text = source(g, mode)
    (work / FILE).write_text(text)
    command = [binary, FILE, "-P", f"G={g}"]
    records = events(design)
    fault = fault_at(design, mode)
    if fault:
        records = records[:2*fault[0]]
    result = dict(source=digest(work / FILE), bytes=len(text.encode()), lines=len(text.splitlines()),
                  events=len(records), fault=fault, engine=replay(work, command, records, fault))
    if quick:
        return result
    artifacts = {}
    verify = ["--verify-map", "out.netmap"]
    for target in (*FORMATS, "netmap"):
        data = success(invoke(work, command, "--emit", target))
        (work / ("out." + target)).write_text(data)
        if target in FORMATS:
            artifacts[target] = data
            verify += ["--verify-" + target, "out." + target]
    verified = json.loads(success(invoke(work, command, *verify)))
    require(verified["ok"] and set(verified["verified"]) == {"map", *FORMATS}, "mapping")
    mapping = json.loads((work / "out.netmap").read_bytes())
    require(mapping["sources"] == {FILE: result["source"]}, "source identity")
    result["netmap"] = digest(work / "out.netmap")
    result["hardware"] = {t: pool.submit(trial, work / t, design, t, artifacts[t], records, fault)
                          for t in FORMATS}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/p48/word/release/xumi"))
    parser.add_argument("--jit", type=Path, default=Path("target/p48/jit/release/xumi"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    args = parser.parse_args()
    initial = sealed()
    builds = dict(interpreter=args.compiler.resolve(strict=True), orc=args.jit.resolve(strict=True))
    identities = {name: digest(exe) for name, exe in builds.items()}
    report = dict(builds=identities, seal=SEAL, cases={})
    if not args.quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with TemporaryDirectory(prefix="strip48-") as tmp, ThreadPoolExecutor(args.jobs) as pool:
        for groups in reversed(GROUPS):
            work = Path(tmp) / str(groups)
            work.mkdir()
            design = case(groups)
            results = dict(refusals=before(work, design, builds, initial), runs={})
            report["cases"][str(groups)] = results
            for mode in ("candidate", "explicit", *FAULTS):
                results["runs"][mode] = run_one(work / mode, design, mode, builds["interpreter"],
                                                 pool, args.quick)
        for groups, results in report["cases"].items():
            for mode, result in results["runs"].items():
                if not args.quick:
                    result["hardware"] = {t: f.result() for t, f in result["hardware"].items()}
                print(groups, mode, result["events"], flush=True)
    require(identities == {name: digest(exe) for name, exe in builds.items()}, "compiler changed")
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
