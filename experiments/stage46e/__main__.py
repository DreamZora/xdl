"""Compare inline channels to the same circuits using the std.crossing library."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage7a.runner import invoke
from ..stage7d.measure import digest, version
from ..stage8c import FORMATS
from ..stage8c.simulation import simulate
from . import CASES, HERE, STD
from .hardware import hardware
from .oracle import Calendar
from .project import audit, change, prepare

FAULTS = {
    "XResetReady": ("drive ready = elapsed == N", "drive ready = elapsed == N - 1",
                    (18, "active", 0, 1), (68, "active", 0, 1)),
    "XEventBridge": ("accept link(ready_out)", "accept link(1)",
                     (179, "pending", 1, 0), (191, "pending", 1, 0)),
    "XAsyncFifo": ("send link(valid_in, data_in)", "send link(valid_in, data_in ^ 1)",
                   (176, "reading", 582, 583), (109, "next_pattern", 132, 133)),
}
INVALID = {
    "wrong_direction": ("XAsyncFifo", "accept link(ready_out)", "accept link(valid_in)", "E_CDC"),
    "reset_polarity": ("XResetReady", "low(rst_n)", "high(rst_n)", "E_RESET"),
    "wrong_edge": ("XEventBridge", "rising(clk_dst)", "falling(clk_dst)", "E_CLOCK"),
}


def mistakes(case):
    a, b = case.clocks
    suffix = ", rst_n = rst_n,\n            valid_in = " + ("request" if case.reverse else "offer")
    return INVALID | {
        "depth_one": (None, f"D = {case.depth}", "D = 1", "E_CHANNEL"),
        "depth_three": (None, f"D = {case.depth}", "D = 3", "E_CHANNEL"),
        "width": (None, f"W = {case.width}", "W = 1", "E_TYPE"),
        "startup_zero": (None, f"N = {case.guard}", "N = 0", "E_PARAM"),
        "same_clock": (None, f"clk_dst = {b}"+suffix, f"clk_dst = {a}"+suffix, "E_DOMAIN"),
    }


def invalid(work, cmd, case):
    result = {}
    for key, (name, old, new, code) in mistakes(case).items():
        path = work/STD/(name+".xum") if name else work/cmd[1]
        orig = path.read_bytes()
        change(path, old, new)
        errors = set()
        for fmt in FORMATS:
            error = invoke(work, cmd, "--emit", fmt, "-o", "bad")
            require(error.returncode == 1 and not error.stdout and code+":" in error.stderr
                    and case.top in error.stderr and not (work/"bad").exists(), error.stderr)
            errors.add(error.stderr.strip())
        require(len(errors) == 1, "different errors between formats")
        result[key] = errors.pop()
        path.write_bytes(orig)
    refusal = invoke(work, cmd[:2])
    require(refusal.returncode == 1 and not refusal.stdout and "E_IMPORT" in refusal.stderr
            and "std.crossing" in refusal.stderr, "missing binding accepted")
    result["unbound"] = refusal.stderr.strip()
    return result


def run(case, binary):
    events, counts = Calendar(case).run()
    report = dict(inputs=counts, faults={})
    for grouped in (False, True):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = prepare(work, binary, case, grouped)
            info = audit(work, cmd, case, grouped)
            sim = simulate(work, cmd, case, events)
            costs = hardware(work, case, events, grouped, None)
            report["library" if grouped else "inline"] = dict(build=info, simulation=sim, hardware=costs)
            if not grouped:
                continue
            report["invalid"] = invalid(work, cmd, case)
            for name, (old, new, *targets) in FAULTS.items():
                path = work/STD/(name+".xum")
                orig = path.read_bytes()
                change(path, old, new)
                fault = targets[case.reverse]
                prefix = events[:fault[0]]
                audit(work, cmd, case, grouped)
                first = simulate(work, cmd, case, prefix, fault)
                result = hardware(work, case, prefix, grouped, fault)
                report["faults"][name] = dict(simulation=first, hardware=result)
                path.write_bytes(orig)
                require(audit(work, cmd, case, grouped) == info, "replacement survived restore")
                simulate(work, cmd, case, prefix)
    require(report["inline"]["simulation"]["events_sha256"] == sim["events_sha256"],
            "different inputs")
    print(case.name, counts, costs, flush=True)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    cli.add_argument("--json", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    tools = dict(xumi=digest(binary), yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        tasks = {c.name: pool.submit(run, c, binary) for c in CASES}
        result = dict(tools=tools, cases={name: job.result() for name, job in tasks.items()})
    require(digest(binary) == tools["xumi"], "compiler changed")
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)+"\n")
    if args.compare:
        expected = json.loads((HERE/"results.json").read_text())
        print("different compiler", expected["tools"]["xumi"] != tools["xumi"])
        expected["tools"]["xumi"] = tools["xumi"]
        require(expected == result, "changed crossing report")


if __name__ == "__main__":
    main()
