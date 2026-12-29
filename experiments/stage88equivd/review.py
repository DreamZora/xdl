"""Verify new records against independently validated RC2 replays and 88d controls."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from ..stage74.report import require
from ..stage88equiv import FORMATS, SYSTEMS
from ..stage88equiv.review import ARCHIVE, read, review as reference
from ..stage88generate import PROGRAMS
from . import HERE

RESULT = HERE / "results.json.gz"
CONTROLS = HERE.parent / "stage88generate/results/controls.json.gz"


def valid_programs(ids):
    require(ids == PROGRAMS, "not testing the new static candidate")


def observable(record):
    # The original R8 harness also stores unpaired runtime counters. Do not use
    # them as performance data. Only these exact fields vary across runs.
    result = deepcopy(record)

    def drop(row, *keys):
        for key in keys:
            value = row.pop(key, None)
            require(type(value) is int and value > 0, key)

    for fmt in FORMATS:
        drop(result["project"]["exports"][fmt], "export_ns")
        target = result["targets"][fmt]
        drop(target, "yosys_peak_kib", "yosys_ns")
        for phase in ("raw", "mapped"):
            drop(target[phase], "compile_ns", "simulation_check_ns")
    return result


def hardware(data, old):
    trial = data["programs"]["B"]
    require(set(data["hardware"]) == set(SYSTEMS), "hardware selection")
    for name, report in data["hardware"].items():
        expected = deepcopy(old["hardware"][name])
        expected["tools"]["compiler_sha256"] = trial
        if name == "r8":
            report, expected = observable(report), observable(expected)
        require(report == expected, name + " hardware or stimulus")
    require(data["faults"] == dict(old["faults"], compiler=trial), "external faults")


def records(data):
    valid_programs(data["programs"])
    old = read(ARCHIVE)
    reference(old)
    baseline = json.loads((HERE / "reference.json").read_bytes())
    require(baseline["program"] == data["programs"]["A"] and
            data["edges"] == {k: baseline["cases"] for k in "AB"}, "directed outputs")
    require(set(data["exports"]) == set(SYSTEMS), "export selection")
    for name, pair in data["exports"].items():
        require(set(pair) == {"A", "B"} and pair["A"] == pair["B"] ==
                old["exports"]["cases"][name]["rc2"], f"{name} generated files")
    for key in ("mapping", "probes"):
        require(data[key] == old[key], key)
    hardware(data, old)


def review(data):
    from ..stage88generate.review import validate

    records(data)
    controls = read(CONTROLS)
    validate(controls)
    require(data["programs"] == controls["build"]["programs"], "wrong executable")
    for name, pair in data["exports"].items():
        system = controls["systems"][name]
        for fmt in (*FORMATS, "map", "netmap"):
            require(pair["B"]["files"][fmt] == system["files"][fmt]["sha256"], f"{name}/{fmt}")
        require(data["mapping"][name]["inputs"] ==
                {k: v["sha256"] for k, v in system["inputs"].items()}, name + " inputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", nargs="?", type=Path, default=RESULT)
    review(read(parser.parse_args().archive))
    print("88d: 24 identical files, 24 candidate replays, 6 fault probes, 14 output errors")
