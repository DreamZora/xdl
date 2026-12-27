"""Checked cold/warm edit pairs, interleaved full runs and host-side monitoring."""
from contextlib import ExitStack
from os import getloadavg
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...baselines import measure
from ...round2.monitor.runner import trace
from . import adapt, events, oracle


def postprocess(work, command, rows, rounds):
    actual = trace(work, command, rows, oracle.OUTPUTS)
    expected = events.decode(rows)
    events.check.pins(actual, rows)
    reference = events.check.named(events.PULSE, events.decode(actual), expected)
    samples = {"pins": [], "pulse": []}
    for i in range(rounds):
        for key in (("pins", "pulse") if not i % 2 else ("pulse", "pins")):
            start = perf_counter_ns()
            if key == "pins":
                events.check.pins(actual, rows)
            else:
                status = events.check.named(events.PULSE, events.decode(actual), expected)
            samples[key].append(perf_counter_ns() - start)
        if status != reference:
            raise ValueError("stateful monitor changed on replay")
    return samples


def measure_all(binary, rows, quick):
    identity = measure.digest(binary)
    load = [getloadavg()]
    rounds, cold_rounds = (1, 1) if quick else (101, 11)
    reports, ready = {}, {}
    with ExitStack() as stack:
        for mode in adapt.MODES:
            source = Path(stack.enter_context(TemporaryDirectory()))
            work = Path(stack.enter_context(TemporaryDirectory()))
            spec = adapt.version(source, mode)
            command = measure.project(work, binary, spec)
            files = {p.name: p.read_text() for p in work.glob("*.xdl")}
            mapping = measure.emit(work, command, "netmap")
            if mapping["sources"] != {k: measure.checksum(v) for k, v in files.items()}:
                raise ValueError("stale source map")
            with measure.launch(work, [binary, "--session-v1"]) as warm:
                try:
                    edits = measure.paired(work, command, spec, files, rows, rounds, warm)
                    measure.finish(warm, 1)
                finally:
                    if warm.poll() is None:
                        warm.kill()
            reports[mode] = dict(sources=mapping["sources"], **edits)
            ready[mode] = (work, command, mapping, rows)
            load.append(getloadavg())
        observations = postprocess(*ready["explicit"][:2], rows, rounds)
        for i in range(cold_rounds):
            for mode in (adapt.MODES if not i % 2 else adapt.MODES[::-1]):
                current = measure.cli_cost(*ready[mode], 1)
                if not i:
                    reports[mode].update(current, cold_rounds=cold_rounds)
                    continue
                if current["vectors_sha256"] != reports[mode]["vectors_sha256"]:
                    raise ValueError("inputs changed")
                for target, item in current["cold"].items():
                    totals = reports[mode]["cold"][target]
                    if item["sha256"] != totals["sha256"]:
                        raise ValueError(f"{mode}/{target} changed")
                    for key in ("ns", "peak_kib"):
                        totals[key].extend(item[key])
        load.append(getloadavg())
    if measure.digest(binary) != identity:
        raise ValueError("compiler changed")
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    return dict(compiler=identity, version=measure.version(binary, "--version"),
                timer=measure.version("/usr/bin/time", "--version"), cpu=cpu,
                python=measure.platform.python_version(), kernel=measure.platform.release(),
                loadavg=load, order=adapt.MODES, postprocess_ns=observations, versions=reports)
