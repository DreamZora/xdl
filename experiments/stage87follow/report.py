"""Audit a fresh 86f + 87f acquisition, with exact 87e stimuli and conditions."""
import argparse
from datetime import datetime
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage87mixed.report import audit
from ..stage87paired import HERE as PREVIOUS, controls as checks, identity
from . import BUILD, CONTROLS, EDITS, HERE

PRIOR = "b60623175d2173a05291ae2864f495833e64da6321e2e4c69f151326d18ee7bb"


def tools():
    receipt = BUILD / "build.json"
    require(digest(receipt) == (HERE / "build.sha256").read_text().strip(), "changed build")
    build = read(receipt)
    last = read(identity.SESSION / "build.json")
    require(build["patch"] == digest(BUILD / "first.patch")
            and build["commit"] == last["commit"] and build["rustc"] == last["rustc"]
            and build["changed"]["src/vectors.rs"] == last["changed"]["src/vectors.rs"],
            "different source or decoder")
    prior = identity.tools()
    require(len(build["compiler"]) == 64 and build["compiler"] not in prior.values(),
            "expected the new 86f binary")
    return dict(prior, fast=build["compiler"])


def controls(data):
    review = checks.review(data, expected_tools=tools())
    prior = read(PREVIOUS / "controls.json.gz")
    require(data["missing"] == prior["missing"], "missing-key diagnostics changed")
    # Arguments, hot vs cold edits and lock results were checked above.
    return review


def admit(gate, controls_path, edits_path):
    require(0 <= gate["load1"] < 12 and gate["controls"] == digest(controls_path)
            and gate["edit_window"] == digest(edits_path), "wrong load or archive")
    edits = read(edits_path)
    ids = tools()
    require(edits["build"] == read(BUILD / "build.json")
            and edits["programs"] == dict(A=ids["base"], R=ids["repeat"], B=ids["fast"]),
            "different edit program")
    host = edits["host"]
    require(host["cpu"] == 12 and datetime.fromisoformat(host["end"]).timestamp()
            < gate["time_ns"] / 1e9, "overlapping edit window")
    review = controls(read(controls_path))
    require(not review["risks"], "extra binding peak")
    return review


def compare(before, now, gate):
    require(before["intervals"]["12"]["end_ns"] < gate["time_ns"]
            < now["intervals"]["10"]["start_ns"], "acquisition order")
    require(before["tools"] == identity.tools() and now["tools"] == tools(), "program swap")
    for key in ("controls", "timed", "inputs"):
        require(before[key] == now[key], "changed " + key)


def report(folder=HERE, controls_path=CONTROLS, edits_path=EDITS):
    gate = read(folder / "gate.json")
    guard = admit(gate, controls_path, edits_path)
    previous = PREVIOUS / "samples.json.gz"
    require(digest(previous) == PRIOR, "different 87e sample")
    data = read(folder / "samples.json.gz")
    compare(read(previous), data, gate)
    result = audit(data, expected_tools=tools())
    result["sample_sha256"] = digest(folder / "samples.json.gz")
    result["bindings"] = guard
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, nargs="?", default=HERE)
    cli.add_argument("--controls", type=Path, default=CONTROLS)
    cli.add_argument("--edits", type=Path, default=EDITS)
    cli.add_argument("--controls-only", action="store_true")
    args = cli.parse_args()
    result = (controls(read(args.controls)) if args.controls_only
              else report(args.folder, args.controls, args.edits))
    print(encode(result).decode(), end="")
