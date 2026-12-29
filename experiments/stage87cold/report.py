"""Validate the same seven requests as 87c and report every failed position."""
import argparse
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87decode import HERE as DECODE
from ..stage87mixed.__main__ import TOOLS
from ..stage87mixed.recheck import FOLDER, compare
from ..stage87mixed.report import audit
from . import HERE

CANDIDATE = "ea435f0db343fa7b62f35380bdfc53e27070afb83185d1875f4fc5ce0448e197"


def tools():
    identity = read(HERE / "builds.json")
    decoder = read(DECODE / "builds.json")
    require(identity["patch"] == digest(HERE / "reuse.patch")
            and all(identity[k] == decoder[k] for k in ("commit", "rustc")), "build provenance")
    builds = identity["builds"]
    for name in ("original", "fast"):
        for key in ("session", "vectors"):
            require(builds[name][key] == decoder["builds"][name][key], "changed decoder")
    require(builds["fast"]["compiler"] == CANDIDATE
            and builds["original"]["compiler"] == TOOLS["base"] == TOOLS["repeat"]
            and builds["original"]["project"] == builds["probe"]["project"]
            == builds["decode_probe"]["project"] != builds["fast_probe"]["project"]
            == builds["fast"]["project"], "wrong trial")
    return dict(TOOLS, fast=CANDIDATE)


def check_pair(gate, before, data):
    require(0 <= gate["load1"] < 12 and before["intervals"]["12"]["end_ns"]
            < gate["time_ns"] < data["intervals"]["10"]["start_ns"], "precondition")
    require(before["tools"] == TOOLS and data["tools"] == tools(), "trial identity")
    for key in ("inputs", "controls", "timed"):
        require(encoded(data[key]) == encoded(before[key]), "changed " + key)


def report(folder=HERE):
    before = read(FOLDER / "samples.json.gz")
    data = read(folder / "samples.json.gz")
    check_pair(read(folder / "gate.json"), before, data)
    result = audit(data, expected_tools=tools())
    prior = read(FOLDER / "decision.json")
    require(prior["second_sha256"] == digest(FOLDER / "samples.json.gz"), "old archive")
    result["risks"] = compare(prior["second"]["risks"], result["decision"]["risks"])
    result["samples_sha256"] = digest(folder / "samples.json.gz")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, nargs="?", default=HERE)
    print(encode(report(cli.parse_args().folder)).decode(), end="")
