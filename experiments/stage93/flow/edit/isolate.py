"""Explain the cost of idle-zero pins in the four-stage consumer, in temporary copies."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware
from ..__main__ import events, LIBRARY, ROOT
from .check import HERE, rows


# Cumulative, one observable boundary at a time. The edits to the three private
# copies are valid only for this caller, which never consumes an invalid word.
STEPS = {
    "conveyor": ("d.valid_out ? d.data_out : 0", "d.data_out"),
    "skid": ("(valid_in ? data_in : 0)", "data_in"),
    "cut_ready": ("occupied ? front : 0", "front"),
    "fifo_pair": ("occupied ? front : 0", "front"),
}


def isolate(work, exe):
    samples, _ = rows()
    pins = dict(clk=1, rst=1, valid_in=1, data_in=8, ready_out=1)
    outputs = dict(ready_in=1, valid_out=1, data_out=8, hops=3, counts=4)
    source = work / "conveyor.xum"
    source.write_text((HERE / "usinglib/final.xum").read_text())
    copytree(LIBRARY, work / "lib")
    (work / "stim").write_text("".join(json.dumps(row) + "\n" for row in samples))
    cmd = [exe, source.name, "--library-root", "lib"]
    results = {}
    for name, (before, after) in STEPS.items():
        path = source if name == "conveyor" else work / "lib/std" / (name + ".xum")
        text = path.read_text()
        require(text.count(before) == 1, name)
        path.write_text(text.replace(before, after))
        trace = call(work, *cmd, "--sim", "stim")
        require(json.loads(trace.splitlines()[-1])["checked"] == len(samples), name)
        case = Case(name, "conveyor", source.read_text(), pins, outputs, {}, events(samples, outputs), {})
        results[name] = hardware(work, cmd, case)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(isolate(Path(tmp), args.compiler.resolve()), indent=2))


if __name__ == "__main__":
    main()
