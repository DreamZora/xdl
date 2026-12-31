"""Recheck archived baselines against their original sources, oracles and measurements."""
import argparse
from hashlib import sha256
from importlib import import_module
import json
from math import ceil
from pathlib import Path
from statistics import median

from ..example_history import ROOT as HISTORY
from .measure import ORDER, affected
from .runner import ROOT, FORMATS, interface, vectors_text


def require(condition, key):
    if not condition:
        raise ValueError(f"stale or incomplete report: {key}")


def percentiles(values, count):
    require(len(values) == count and all(type(v) is int and v > 0 for v in values), "samples")
    return f"{median(values)/1e6:.3f}/{sorted(values)[ceil(.95 * count)-1]/1e6:.3f}"


def verify(name, report, cost):
    spec = import_module(f".{name}", __package__)
    rows, details = spec.suite()
    case = interface(spec, rows)
    design = report["design"]
    mapping = design["mapping"]
    sources = {Path(p).name: (HISTORY / p).read_bytes() for p in spec.SOURCES}
    require(report["top"] == cost["top"] == case.name and report["paths"] == 10, "top")
    require(report["samples"] == cost["samples"] == len(rows)
            and report["seed"] == cost["seed"] == spec.SEED
            and report["details"] == json.loads(json.dumps(details)), "oracle")
    require(report["engines"].keys() == {"interpreter", "orc"}
            and report["engines"]["interpreter"] == cost["compiler"], "engine")
    require(mapping["sources"] == cost["sources"] == {
        k: sha256(v).hexdigest() for k, v in sources.items()}, "sources")
    require(design["vectors_sha256"] == cost["vectors_sha256"]
            == sha256(vectors_text(case).encode()).hexdigest(), "vectors")
    require(cost["counts"]["register_bits"] == mapping["state_bits"], "state")
    require(set(design["hardware"]) == set(FORMATS), "formats")
    for target, hardware in design["hardware"].items():
        require(all(hardware[k] == cost["cold"][target][k] for k in ("sha256", "bytes")), target)
    require(report["faults"].keys() == spec.FAULTS.keys(), "mutations")
    for fault, (file, original, _, diff) in spec.FAULTS.items():
        item = report["faults"][fault]
        text = sources[file].decode()
        require(text.count(original) == 1 and item["source"] == file
                and item["line"] == text[:text.index(original)].count("\n")+1
                and set(item["hardware"]) == set(FORMATS)
                and item["first_difference"] == list(diff), fault)
    first = next(iter(spec.FAULTS))
    fault = report["faults"][first]
    n, phase, pin, want, got = fault["first_difference"]
    schedule = cost["schedule"]
    diag = schedule["fault"]["diagnostic"]
    require(cost["fault"] == dict(name=first, file=fault["source"], line=fault["line"])
            and cost["prefix"] == min(len(rows), max(n, 32))
            and diag["event"] == dict(index=n, phase=phase, signal=pin, expected=want,
                                      actual=got, kind="sample", inputs=rows[n-1][0])
            and [diag["primary"][k] for k in ("line", "column")] == fault["diagnostic"]
            and diag["secondary"]["line"] == n, "edit")
    require(schedule["replay"]["plan_reused"] and not schedule["check"]["rebuilt"]
            and set(schedule["repair"]["rebuilt"]) == affected(spec.GRAPH, Path(fault["source"]).stem)
            and schedule["repair"]["response_sha256"] == schedule["replay"]["response_sha256"],
            "invalidation")
    require(cost["rounds"] == 101 and cost["cold_rounds"] == 11, "rounds")
    samples = cost["times_ns"]
    steps = ("check", "replay", "fault", "repair")
    timing = {(s, t): percentiles(samples[s][t], 101) for s in steps for t in ("cold", "warm")}
    cold = [percentiles(cost["cold"][t]["ns"], 11) for t in ORDER]
    rss = [v for t in ORDER for v in cost["cold"][t]["peak_kib"]]
    require(len(rss) == 11*len(ORDER) and min(rss) > 0, "peak memory")
    print(case.name, len(rows), "cycles", len(spec.FAULTS), "faults", mapping["state_bits"], "bits")
    print("warm", *(timing[s, "warm"] for s in steps), "cold replay", timing["replay", "cold"])
    print(*ORDER, *cold, "peak KiB", max(rss))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, nargs="?", default=ROOT / "docs/measurements")
    directory = cli.parse_args().directory
    for name in ("fir", "cordic", "fixed", "rle"):
        verify(name, *(json.loads((directory / f"{name}{suffix}.json").read_text())
                       for suffix in ("", "-cost")))


if __name__ == "__main__":
    main()
