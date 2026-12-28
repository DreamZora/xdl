"""Verify archived identities, mapping coverage and the three original replay contracts."""
import gzip
import json

from ..n4a.hardware.report import validate
from ..r8.hardware.pins import inspect
from ..r8.hardware.test_archive import render, trace
from ..stage74.report import require, sha
from ..stage74systems import _archive
from . import FORMATS, HERE, OUTPUTS, PROGRAMS, SYSTEMS

ARCHIVE = HERE / "results.json.gz"
CONTROL = HERE.parent / "stage88release/results/controls.json.gz"
COVERAGE = {
    # Definitions, instances including root, RAM/ROM banks, words, SV/V tokens, IL locations.
    "r6c": (14, 14, 2, 512, 2293, 2498, 5246, 108845),
    "n4b": (32, 65, 13, 1553, 4147, 4582, 8874, 353506),
    "r8": (20, 23, 3, 516, 3343, 3573, 7373, 124071),
}


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def prior(case, filename="results"):
    return json.loads((HERE.parent / case / "hardware" / (filename + ".json")).read_bytes())


def releases(data, control):
    reports = data["exports"]
    require(reports["programs"] == PROGRAMS and control["build"]["programs"] ==
            dict(A=PROGRAMS["rc2"], B=PROGRAMS["trial"]), "static identity")
    require(reports["cases"].keys() == data["mapping"].keys() == SYSTEMS.keys(), "missing design")
    for name, roles in reports["cases"].items():
        require(roles.keys() == PROGRAMS.keys() and roles["trial"] == roles["rc2"], name)
        hashes = roles["trial"]["files"]
        require(set(hashes) == set(OUTPUTS) and all(map(sha, hashes.values())), "missing artifact")
        expected = control["systems"][name]["files"]
        for fmt in (*FORMATS, "map", "netmap"):
            require(expected[fmt]["sha256"] == hashes[fmt], f"{name} {fmt} differs from controls")
        for fmt, files in (("map", ["sv", "v"]), ("netmap", FORMATS)):
            require(roles["trial"]["receipts"][fmt] ==
                    dict(ok=True, top=SYSTEMS[name], verified=["map", *files]), fmt)
        mapped = data["mapping"][name]
        inputs = control["systems"][name]["inputs"]
        require(mapped["inputs"] == {k: v["sha256"] for k, v in inputs.items()}, "wrong workload")
        if name != "r8":
            profile = "pipe/race" if name == "r6c" else "irq"
            require(mapped["project"] == _archive(name)["projects"][profile]["manifest_sha256"],
                    "wrong project")
        banks = mapped["banks"]
        sizes = (mapped["definitions"], mapped["instances"], len(banks), sum(banks.values()),
                 *(mapped["locations"][k] for k in ("sv", "v", "rtlil", "gates")))
        require(sizes == COVERAGE[name] and set(mapped["outputs"]) == set(FORMATS), name)
        require(mapped["resets"] == (prior("r8", "final-map")["resets"] if name == "r8" else {}),
                "physical reset links")
        for fmt, output in mapped["outputs"].items():
            require(output["sha256"] == hashes[fmt] and output["lines"] > 0, "mapping outputs")


def probes(data):
    require(set(data) == {"r6c", "n4b"}, "missing crossed probes")
    for name, first, line, sv, v in (("r6c", 4, 331, 2154, 2682), ("n4b", 6, 387, 4226, 5195)):
        row = data[name]
        require(row["file"] == SYSTEMS[name] + ".xdl" and row["source"] ==
                dict(line=line, column=36, end_column=43), "probe source")
        require(set(row["results"]) == {"sv", "v"}, "probe formats")
        for fmt, location in (("sv", sv), ("v", v)):
            report = row["results"][fmt]
            require(report["site"] == dict(line=location, column=26, end_column=40)
                    and sha(report["corrupted"]) and report["error"] ==
                    f"sample {first} after: mem_rd_data={8192:032b} expected {0:032b}", "probe mismatch")


def hardware(data):
    records = data["hardware"]
    require(records.keys() == SYSTEMS.keys(), "hardware selection")
    for name, report in records.items():
        old = prior(name)
        tools = report["tools"]
        require(tools["compiler_sha256"] == PROGRAMS["rc2"] and
                all(tools[k] == old["tools"][k] for k in ("iverilog", "vvp", "yosys")), "hardware tools")
        hashes = data["exports"]["cases"][name]["rc2"]["files"]
        if name == "r6c":
            for k in ("inputs", "projects"):
                require(report[k] == {"pipe/race": old[k]["pipe/race"]}, f"R6c {k}")
            files = report["projects"]["pipe/race"]
        elif name == "n4b":
            require(set(report["profiles"]) == {"irq"}, "N4b profile")
            irq = report["profiles"]["irq"]
            validate(irq)
            require(irq == old["profiles"]["irq"] and irq["source"]["netmap_sha256"] == hashes["netmap"]
                    and irq["source"]["project_sha256"] == data["mapping"][name]["project"], "N4b IRQ")
            files = {k: v["export"] for k, v in irq["results"].items()}
        else:
            pins = report["observed"]
            require(pins == old["observed"] == inspect(trace(render(pins)))
                    and report["bench_sha256"] == old["bench_sha256"], "two-clock pin trace")
            project = report["project"]
            require(project["netmap"] == hashes["netmap"] and set(report["targets"]) == set(FORMATS)
                    and all(project[k] == old["project"][k] for k in ("graph", "sources", "images")),
                    "R8 physical design")
            for fmt, result in report["targets"].items():
                for key in ("clocks", "cells", "flops", "combinational"):
                    require(result[key] == old["targets"][fmt][key], f"{fmt} {key}")
                for phase in ("raw", "mapped"):
                    require(result[phase]["sha256"] == pins["trace_sha256"], f"{fmt} {phase}")
            files = project["exports"]
            require(data["faults"] == dict(prior("r8", "faults"), compiler=PROGRAMS["rc2"])
                    and data["faults"]["verilog"] == hashes["v"], "R8 external fault")
        require(set(files) == set(FORMATS) and all(files[k]["sha256"] == hashes[k] for k in files),
                f"{name} replayed a different circuit")


def review(data):
    releases(data, read(CONTROL))
    probes(data["probes"])
    hardware(data)


if __name__ == "__main__":
    review(read(ARCHIVE))
    print("88c: 3 designs, 12 identical hardware files, 24 full replays and 6 fault checks")
