"""Feed a reduced bench trace and two generated memory implementations to verify."""
import argparse
import json
from pathlib import Path
from shutil import copy
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage134equiv.__main__ import sandbox
from experiments.stage78lang import require

HERE = Path(__file__).parent.resolve()


def shrink(compiler, tree, root):
    src = tree / 'stage146'
    copy(src / "dispatcher.xum", root / "dispatcher.xum")
    plan = (src / "return.toml").read_text()
    (root / "fifo.toml").write_text(plan.replace('order = "any"', 'order = "fifo"'))
    fault = subprocess.run([compiler, "bench", "dispatcher.xum", "--plan", "fifo.toml", "--shrink"],
                           cwd=root, capture_output=True, timeout=30)
    require(fault.returncode == 1, (fault.returncode, fault.stderr))
    rows = json.loads(fault.stdout)["reduced"]["trace"]
    require([row["source_step"] for row in rows] == [1, 10, 11, 12], rows)
    events = [dict(inputs=row["inputs"] | dict(clk=level)) for row in rows for level in (0, 1)]
    # Only the first accepted value and its latency vary. The second lane
    # should be presented at step four, immediately before acknowledgement.
    events[3]["inputs"].update(delay=[2, 3], value=[17, 21])
    events[6]["expect"] = dict(done=1, retired=1, reply="inputs.4.value")
    return dict(format="xumi-calendar-v1", first=2, events=events)


def generate(compiler, tree, root):
    contract = (tree / "stage149/device/capture.toml").read_text().replace("depth = 256", "depth = 2")
    for variant in ("parallel", "banked"):
        (root / "plan.toml").write_text(contract + f'\npolicy="{variant}"\n')
        result = subprocess.run([compiler, "memory", "generate", "plan.toml", "--out", variant],
                                cwd=root, capture_output=True, timeout=30, check=True)
        require(json.loads(result.stdout)["policy"] == variant, result)


def check(compiler, root, short):
    verify = sandbox(root, compiler)

    def run(plan, status, *args):
        (root / "events.json").write_text(json.dumps(plan))
        return verify(status, *args, "--calendar", "events.json")

    failure = run(short, "counterexample", "dispatcher.xum")
    require(failure["paths"] == failure["failed_paths"] == 4, failure)
    w = failure["witness"]
    require((w["step"], w["pin"], w["expected"], w["actual"]) == (7, "reply", 17, 34), w)
    short["events"][6]["expect"]["reply"] = "inputs.6.value"
    require(run(short, "bounded", "dispatcher.xum")["paths"] == 4, "B should finish first")

    plan = json.loads((HERE / "interleave.json").read_text())
    pair = ["parallel/capture.xum", "--equiv", "banked/capture.xum"]
    require(run(plan, "bounded", *pair)["paths"] == 2, "two different banks")
    plan["events"][2]["inputs"]["wa"] = [2, 0]
    mismatch = run(plan, "counterexample", *pair)
    require(mismatch["failed_paths"] == 2 and mismatch["paths"] == 4, mismatch)
    w = mismatch["witness"]
    require((w["step"], w["pin"], w["expected"], w["actual"]) == (3, "grant", 3, 1), w)
    print("Dispatcher: four wrong ordering assumptions, four checked replies")
    print("Memory: two separate-bank matches, two same-bank grant differences")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    compiler = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        short = shrink(compiler, HERE.parent, root)
        generate(compiler, HERE.parent, root)
        check(compiler, root, short)


if __name__ == "__main__":
    main()
