"""Host-side integration checks; the isolated process only receives native inputs."""
import argparse
import json
from pathlib import Path
from shutil import copy
from subprocess import run
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage133bind.sandbox import isolate
from experiments.stage78lang import require

HERE = Path(__file__).parent


def exercise(exe, reviewer, work):
    commands = {path: [*isolate(path, work), "/xumi"] for path in {exe, reviewer}}

    def execute(*args, program=exe, error=None):
        out = run([*commands[program], *args], text=True, capture_output=True, timeout=60)
        if error:
            require(out.returncode and error in out.stderr and not out.stdout, out)
        else:
            require(not out.returncode, (args, out.stderr))
        return out

    def trace(*args):
        return json.loads(execute("trace", *args, "--json").stdout)

    for name in ["lanes.xum", "lanes.jsonl", "writes.json"]:
        copy(HERE / name, work)
    events = work / "lanes.jsonl"
    original = events.read_text()
    refs = ["--reference", "writes.json"]
    lanes = ["lanes.xum", "--events", "lanes.jsonl", "--path", "q", "--sample", "10"]
    result = trace(*lanes, "--history", "9", *refs)
    require(all(c["status"] == "matched" for c in result["reference"]), result)
    read = next(row for row in result["rows"] if row["path"] == "lanes.sampled")
    require(read["read"]["sample"] == 8 and read["value"] == 165, read)
    require([(w["sample"], w["owner"]["actual"], w["bits"]) for w in read["writes"]]
            == [(6, 2, "0xf"), (4, 1, "0xf0")], read)
    require(trace(*lanes, "--history", "1", *refs)["reference"][1]["status"]
            == "outside_history", "short history")
    events.write_text(original.replace('"q":165', '"q":166', 1))
    fault = run([*commands[exe], "lanes.xum", "--events", "lanes.jsonl"],
                text=True, capture_output=True, timeout=60)
    require(fault.returncode == 1 and "E_MISMATCH: event 8" in fault.stderr, fault)
    (work / "fault.log").write_text(fault.stderr)
    diff = trace("lanes.xum", "--events", "lanes.jsonl", "--mismatch", "fault.log",
                 "--history", "7", *refs)
    require(diff["query"]["bits"] == "0x3", diff["query"])
    read = next(row for row in diff["rows"] if row["path"] == "lanes.sampled")
    require([w["sample"] for w in read["writes"]] == [6], read)
    events.write_text(original.replace('"addr":2', '"addr":1'))
    execute("trace", *lanes, error="E_RAM_COLLISION")
    events.write_text(original)
    require(trace(*lanes, "--history", "9", *refs) == result, "collision recovery")
    print("10 events: two write owners, collision rejected and restored")

    press = HERE.parent / "stage156hold"
    for name in ["press.xum", "press_lane.xum"]:
        copy(submitted(press / "answers") / "press/review/3" / name, work)
    copy(press / "press/sample_delay.xum", work)
    copy(HERE.parents[1] / "docs/measurements/ai-edits/guard/press/witness.jsonl", work)
    command = ["press.xum", "--lib", "press_lane.xum", "--lib", "sample_delay.xum",
               "--sim", "witness.jsonl"]
    sample = "press.right.sample"
    (work / "clear.json").write_text(json.dumps([
        {"sample": 3, "path": sample, "value": 0, "transaction": "clear"}
    ]))
    lane = work / "press_lane.xum"
    original = lane.read_text()
    for failed in (True, False):
        lane.write_text(original.replace("flush ? 0 : (en ? d : sample)",
                                         "en ? (flush ? 0 : d) : sample") if failed else original)
        result = trace(*command, "--path", "yr", "--sample", "4", "--history", "2",
                       "--reference", "clear.json")
        require(result["query"]["observed"] == (9 if failed else 0), result)
        check, = result["reference"]
        require(check["status"] == ("missing_write" if failed else "matched"), check)
        target = next(row for row in result["rows"] if row["path"] == sample)
        require(target["latest"]["sample"] == (2 if failed else 3), target)
        require(target["choices"][0]["selected"] == ("else" if failed else "then"), target)
    require(json.loads(execute(*command).stdout.splitlines()[-1])["checked"] == 4, "clear replay")
    print("4 samples: held at sample 3, incorrect output 9 at sample 4, corrected to 0")

    for name in ["readout.xum", "sample_stage.xum", "activity.xum"]:
        copy(HERE.parent / "stage124/ports" / name, work)
    for name in ["adjustments.jsonl", "activity.jsonl", "review.json", "wiring.json"]:
        copy(HERE.parent / "stage156" / name, work)
    top = ["readout.xum", "--lib", "sample_stage.xum", "--lib", "activity.xum", "-P", "W=7"]
    compact = execute("assist", *top, "--review", "review.json", "--compact", program=reviewer)
    (work / "first.json").write_text(compact.stdout)
    trace_args = [*top, "--sim", "adjustments.jsonl", "--mismatch", "first.json"]
    result = trace(*trace_args)
    pin = result["query"]
    require((pin["path"], pin["sample"], pin["observed"]) == ("readout.left", 2, 127), pin)
    copy(HERE.parent / "stage156/add.xum", work / "sample_stage.xum")
    execute("trace", *trace_args, error="E_STALE")
    require(json.loads(execute(*top, "--sim", "adjustments.jsonl").stdout.splitlines()[-1])
            ["checked"] == 3, "adjustment recovery")
    print("compact: left=127, stale observation rejected after fix, 3 samples restored")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--reviewer", type=Path, help="frozen stage 160 executable for split builds")
    args = parser.parse_args()
    with TemporaryDirectory() as root:
        exercise(args.exe, args.reviewer or args.exe, Path(root))
