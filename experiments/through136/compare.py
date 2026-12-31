"""Host acceptance for a single, layered hardware comparison in an empty root."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from ..stage135.recheck import require, sandbox


def check(compiler, tools, chipdb):
    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = root / "project"
        runs = root / "runs"
        project.mkdir()
        runs.mkdir()
        shutil.copytree(here / "encoder", project / "through136/encoder")
        target = project / "stage135"
        target.mkdir()
        for name in ("origin.toml", "tiles.toml", "hx.toml"):
            shutil.copyfile(here.parent / "stage135" / name, target / name)
        prefix = sandbox(compiler, tools, chipdb, project, runs)

        def run(*args, code=0):
            result = subprocess.run([*prefix, *args], timeout=90, capture_output=True)
            require(result.returncode == code and not result.stderr, (args, result))
            return json.loads(result.stdout)

        old, new = "through136/encoder/before.xum", "through136/encoder/after.xum"
        budget = "through136/encoder/budget.toml"
        rules = (project / budget).read_text()
        design = (project / new).read_text()
        vectors = "through136/encoder/vectors.jsonl"
        stimulus = "".join(json.dumps({"inputs": json.loads(row)["inputs"]}) + "\n"
                           for row in (project / vectors).read_text().splitlines())
        (project / "check.jsonl").write_text(stimulus)
        monitor = (new, "--verify", "--sim", "check.jsonl")
        command = ("diff", old, new, "--sim", vectors, "--timing", "through136/encoder/ports.xumt",
                   "--synth", "sv", "--yosys", "/eda/bin/yosys", "--budget", budget,
                   "--equiv", "--equiv-yosys", "/eda/bin/yosys", "--json")
        physical = ("--target", "through136/encoder/device.toml", "--toolchain", "tools.toml",
                    "--physical-out", "/runs/placed")

        # Neither a passing FF budget nor an equal interface catches this shift.
        (project / new).write_text(design.replace("shr(captured, 1)", "shr(captured, 2)"))
        failure = run(*monitor, code=1)["first"]
        require((failure["row"], failure["name"], failure["values"]["code"]) == (4, "boundary", 10),
                failure)
        fault = run(*command, "--capture", "/runs/bad.json")
        first = fault["behavior"]["first_difference"]
        require((first["index"], first["phase"], first["old"], first["new"]) == (4, "after", 12, 10)
                and fault["equivalence"]["status"] == "counterexample"
                and fault["synthesis"]["status"] == "ok", fault)
        replay = run("diff", "--replay-bundle", "/runs/bad.json", "--json")
        require(replay["behavior"]["first_difference"] == first, replay)
        (project / new).write_text(design)

        # A budget failure is distinct from an invalid comparison.
        (project / budget).write_text(rules.replace("max = 8", "max = 7"))
        exceeded = run(*command, code=2)
        require(exceeded["synthesis"]["status"] == "exceeded"
                and not exceeded["behavior"]["different"], exceeded)
        (project / budget).write_text(rules)
        checked = run(*monitor)
        require([r["status"] for r in checked["rules"]] == ["bounded_pass", "covered"], checked)
        result = run(*command, *physical)
        require(result["changed"] and not result["behavior"]["different"], result["behavior"])
        for phase, count in (("before", 20), ("after", 21)):
            actual = result["behavior"][phase]
            require(actual["status"] == "matching" and actual["compared"] == count, actual)
        proof = result["equivalence"]
        require((proof["status"], proof["first"], proof["last"]) == ("bounded", 2, 8), proof)
        synth = result["synthesis"]
        require(synth["status"] == "ok" and synth["budget"][0]["actual"] == 8, synth["budget"])
        placed = result["physical"]
        require(placed == json.loads((runs / "placed/comparison.json").read_text()), "stale report")
        require(placed["budget"]["passed"] and placed["timing"]["status"] == "incomplete", placed)
        for side in ("old", "new"):
            cells = placed[side]["mapped"]
            require(cells["ff"] == 8 and cells["lut"] == 3, cells)
        print(json.dumps({"first": first, "budget": synth["budget"],
                          "logic_cells": [placed[k]["routes"][0]["logic"] for k in ("old", "new")],
                          "delta": placed["delta"]}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "tools", "chipdb"):
        parser.add_argument(name, type=Path)
    opts = parser.parse_args()
    check(opts.compiler.resolve(), opts.tools.resolve(), opts.chipdb.resolve())
