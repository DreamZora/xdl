"""Replay the independent three-clock telemetry system from the repository root."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage5.runner import edit
from experiments.stage7a.runner import invoke, success
from experiments.stage8c.hardware import FILES
from experiments.stage8c.simulation import trace
from experiments.stage8c.structure import require
from .delivery import deliver, inspect, interface
from .trace import CASES, HERE, OPTIONS, TOP, calendar, command, long_run, short

ENCODER = "wire/framing/encoder.xum"
FORMATTER = "wire/framing/escape_byte.xum"
FAULTS = {
    "wrong_source": (TOP, "record_a = left.payload", "record_a = right.payload",
                     (32, "data_tx", 94, 93)),
    "ignore_stall": (ENCODER, "let transfer = visible & ready", "let transfer = visible",
                     (29, "last_tx", 0, 1)),
    "drop_suffix": (ENCODER, "next suffix = transfer", "next suffix = clear ? 0 : transfer",
                    (37, "last_tx", 1, 0)),
    "count_prefix": (ENCODER, "(finish ? completed", "(transfer ? completed",
                     (32, "sent_tx", 0, 1)),
}


@contextmanager
def changed(path, before, after):
    source = path.read_text()
    path.write_text(edit(source, before, after))
    try:
        yield source[:source.index(before)].count("\n") + 1
    finally:
        path.write_text(source)


def reject(work, cmd, options, *markers):
    result = invoke(work, cmd, *options)
    require(result.returncode == 1 and not result.stdout and
            all(m in result.stderr for m in markers), result.stderr[:500])
    return result.stderr.splitlines()[0]


def failures(work, cmd, events):
    report = {}
    for name, (file, before, after, first) in FAULTS.items():
        with changed(work / file, before, after) as line:
            result = invoke(work, cmd, *OPTIONS)
            trace(result, interface(8), events, False, first)
            report[name] = dict(injected=f"{file}:{line}", first=result.stderr.strip())
    return report


def run_case(work, compiler, case, quick):
    cmd = command(compiler, case)
    events, stats = calendar(work, case, "short")
    result = dict(shape=inspect(work, cmd, case, 8), short=stats)
    result["missing"] = reject(work, [compiler, TOP, "--library-root", "sensor",
                                      "--library-root", "wire"], ["--emit", "ir"],
                               "sensor/telemetry/sampler.xum:1:8: E_IMPORT", "transit.queue")
    short(work, cmd, interface(8), events, known=True)
    success(invoke(work, cmd, "--emit", "netmap", "-o", "map.json"))
    (work / "original").mkdir()
    shutil.copy(work / "map.json", work / "original")
    if not quick:
        result["outputs"] = deliver(work, cmd, interface(8), events, result["shape"])
        for filename in FILES.values():
            shutil.copy(work / filename, work / "original")
    result["faults"] = failures(work, cmd, events)

    # Change only the byte policy. Additional backpressure changes subsequent offers.
    with changed(work / FORMATTER, "(octet == 126)", "(octet == 126) | (octet == 17)"):
        result["stale"] = reject(work, cmd, ["--verify-map", "original/map.json"],
                                 "E_STALE_MAP", FORMATTER)
        local_events, result["local"] = calendar(work, case, "local")
        short(work, cmd, interface(8), local_events)
        if not quick:
            success(invoke(work, cmd, "--emit", "netmap", "-o", "map.json"))
            result["local_outputs"] = deliver(work, cmd, interface(8), local_events, result["shape"])

    # Widen the producer alone. Then propagate the change through both libraries
    # and the external pin, using TAG as the single configuration point.
    with changed(work / TOP, "left = capture.sampler[BINS = BINS, D = D, T = TAG]",
                 "left = capture.sampler[BINS = BINS, D = D, T = 9]"):
        result["mixed"] = reject(work, cmd, ["--emit", "ir"], "monitor.xum:33:51: E_TYPE",
                                 "wire_out.record_a", "Uint(32)", "Uint(33)", ENCODER)

    wide = command(compiler, case, 9)
    result["wide_shape"] = inspect(work, wide, case, 9)
    wide_events, result["wide"] = calendar(work, case, "wide")
    short(work, wide, interface(9), wide_events)
    require(max(result["wide"][f"prior_max_{s}"] for s in "ab") >= 256, "ninth bit not seen")
    if not quick:
        success(invoke(work, wide, "--emit", "netmap", "-o", "map.json"))
        result["wide_outputs"] = deliver(work, wide, interface(9), wide_events, result["wide_shape"])

    # With all edits undone, the candidate must regenerate the original outputs.
    restored = ["--verify-map", "original/map.json"]
    if not quick:
        for fmt, filename in FILES.items():
            restored.extend([f"--verify-{fmt}", "original/" + filename])
    result["rollback"] = json.loads(success(invoke(work, cmd, *restored)))
    require(result["rollback"]["ok"], result["rollback"])
    _, again = calendar(work, case, "short")
    require(again == stats, "rollback calendar")
    short(work, cmd, interface(8), events)
    if not quick:
        result["long"] = long_run(work, cmd, case)
    return result


def version(tool, flag):
    output = subprocess.check_output([tool, flag], text=True, stderr=subprocess.STDOUT)
    return output.splitlines()[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="short interpreter and edit tests only")
    parser.add_argument("--json", type=Path)
    options = parser.parse_args()
    report = dict(python=platform.python_version(), quick=options.quick)
    if not options.quick:
        report.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    for case in CASES:
        with TemporaryDirectory() as directory:
            work = shutil.copytree(HERE / "design", Path(directory) / "system")
            report[case] = run_case(work, options.compiler.resolve(), case, options.quick)
        print(f"{case}: {report[case]['shape']['paths']} instances, "
              f"{report[case]['short']['events']} events, 4 faults, 2 edits, rollback OK")
        if not options.quick:
            print(f"4 formats before/after synthesis, {report[case]['long']['events']} long events")
    if options.json:
        options.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
