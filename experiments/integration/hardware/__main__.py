"""Collect the newly executed harness reports or check their frozen results offline."""
import argparse
import json
from pathlib import Path

from ...stage72 import encode
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88equiv import FORMATS, SYSTEMS
from ...stage88equivd.review import RESULT as REFERENCE, hardware, review as validate_reference
from ...stage88release.prepare import save
from .. import RECEIPT
from .. import delivery
from . import RESULT, guards


def outputs(data):
    receipt = read(RECEIPT)
    require(data["build"] == receipt and data["programs"] == receipt["programs"], "wrong build")
    old = read(REFERENCE)
    validate_reference(old)
    require(data["programs"]["A"] == old["programs"]["A"] and
            data["programs"]["B"] not in old["programs"].values(), "stale executable")
    for field in ("exports", "mapping", "edges", "probes"):
        require(encode(data[field]) == encode(old[field]), field)
    controls = read(delivery.HERE / "results/controls.json.gz")
    delivery.validate(controls, production=False)
    for name in SYSTEMS:
        system = controls["systems"][name]
        require(data["mapping"][name]["inputs"] ==
                {k: v["sha256"] for k, v in system["inputs"].items()}, f"{name} sources")
        files = data["exports"][name]["B"]["files"]
        for fmt in (*FORMATS, "map", "netmap"):
            require(files[fmt] == system["files"][fmt]["sha256"], f"{name}/{fmt} delivery")
    guards.review(data["guards"])
    return old


def review(data):
    old = outputs(data)
    hardware(data, old)
    return {k: data["mapping"][k]["locations"] for k in SYSTEMS}


def collect(work):
    data = read(work / "outputs.json.gz")
    for key in ("hardware", "faults"):
        require(key not in data, "hardware must come from the new harness reports")
    data["hardware"] = {k: read(work / f"{k}.json") for k in SYSTEMS}
    data["faults"] = read(work / "faults.json")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", type=Path, help="work directory of replay and outputs")
    parser.add_argument("archive", nargs="?", type=Path, default=RESULT)
    opts = parser.parse_args()
    data = collect(opts.collect) if opts.collect else read(opts.archive)
    print(json.dumps(review(data), sort_keys=True))
    if opts.collect:
        save(opts.archive, data)
