"""Measure complete CLI exports and repeat requests with identical project sources."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..interconnect.measure import cold
from ..interrupts import generate
from ..mcu.replay import command
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from ..stage7d.measure import digest, version
from .system_netlist import TARGETS


def schedule():
    # Each format gets each position twice, reversing the order in the second half.
    for order in (TARGETS, TARGETS[::-1]):
        for start in range(len(order)):
            yield order[start:] + order[:start]


def collect(folder, compiler, expected):
    generate.project(folder, "irq")
    args = command(folder, "Mcu")
    message = dict(version=1, top=args[0], libs=args[2::2])
    outputs = {}

    def cached(proc, target, first=False):
        start = perf_counter_ns()
        reply = request(proc, dict(message, emit=[target]))
        elapsed = perf_counter_ns() - start
        if not reply["ok"] or len(reply["rebuilt"]) != (27 if first else 0):
            raise ValueError(f"{target}: unexpected cache miss or failed request")
        data = reply["artifacts"][target].encode()
        if sha256(data).hexdigest() != expected[target]["sha256"]:
            raise ValueError(f"{target}: session differs from the replayed file")
        return elapsed

    with launch(folder, [compiler, "--session-v1"]) as proc:
        try:
            for target in TARGETS:
                cached(proc, target, first=target == TARGETS[0])
                outputs[target] = dict(sha256=expected[target]["sha256"],
                                       bytes=expected[target]["bytes"], runs=[])
            for order in schedule():
                for target in order:
                    _, stats = cold(folder, [compiler, *args, "--emit", target])
                    if stats["sha256"] != expected[target]["sha256"]:
                        raise ValueError(f"{target}: cold build differs from replay")
                    outputs[target]["runs"].append(dict(cold_ns=stats["ns"],
                                                        cold_peak_kib=stats["peak_kib"],
                                                        session_ns=cached(proc, target)))
            finish(proc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
    for result in outputs.values():
        result["median_ns"] = {mode: median(run[mode+"_ns"] for run in result["runs"])
                               for mode in ("cold", "session")}
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--system", type=Path, required=True, help="full four-output MCU report")
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json.resolve() in (compiler, args.system.resolve()):
        parser.error("choose a separate output")
    binary = digest(compiler)
    report = json.loads(args.system.read_text())
    if report["compiler"] != binary or report["quick"] or set(report["targets"]) != set(TARGETS):
        parser.error("expected the full system run of this compiler")
    with TemporaryDirectory() as tmp:
        data = collect(Path(tmp), compiler, report["builds"]["irq"])
    if digest(compiler) != binary:
        raise ValueError("compiler changed during measurement")
    cpu = next(x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
               if x.startswith("model name"))
    result = dict(compiler=binary, version=version(compiler, "--version"), cpu=cpu,
                  cpus=sorted(os.sched_getaffinity(0)), python=platform.python_version(),
                  platform=platform.platform(), order=list(schedule()), formats=data)
    args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for target, profile in data.items():
        print(target, profile["median_ns"])


if __name__ == "__main__":
    main()
