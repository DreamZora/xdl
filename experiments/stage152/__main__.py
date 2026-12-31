"""Only the xumi executable and the fixtures are available in the guest."""
import argparse
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory

from experiments.stage134equiv.__main__ import sandbox
from experiments.iteration.standalone import isolated_run
from experiments.stage78lang import require
from .queue.oracle import sequences, expected

HERE = Path(__file__).parent.resolve()


def save(root, name, data):
    (root / name).write_text(json.dumps(data) + "\n")


def compare(run, source, pins, predicted):
    rows = [dict(inputs=p, expect=q) for p, q in zip(pins, predicted, strict=True)]
    data = "".join(json.dumps(r) + "\n" for r in rows).encode()
    *observed, summary = map(json.loads, run(source, "--events", "-", data=data).splitlines())
    require(summary == dict(engine="interpreter", checked=len(rows), events=len(rows), status="ok"),
            (source, summary))
    require([r["after"] for r in observed] == predicted, (source, observed))


def independent(run, cell):
    for first, second in product(range(4), repeat=2):
        rows = [r["inputs"].copy() for r in cell["events"]]
        rows[3]["data"], rows[5]["data"] = first, second
        for name, word in [("cell.xum", first & 2 | second & 1), ("overwrite.xum", second)]:
            compare(run, name, rows, [dict(q=None), *[dict(q=0)] * 5, dict(q=word), dict(q=word)])
    for rows in sequences():
        for name in ("good", "equivalent", "bad"):
            compare(run, f"{name}.xum", rows, list(expected(rows, name == "bad")))
    print("Independent pin expectations: 2 x 128 memory and 3 x 832 FIFO events")


def check(root, verify, plan, good, bad, equivalent, failures, step, signal):
    save(root, "plan.json", plan)
    scope = ["--calendar", "plan.json"]
    total = 16 if good == "cell.xum" else 32
    accepted = verify("bounded", good, "--equiv", equivalent, *scope)
    properties = verify("bounded", good, *scope)
    for report in [accepted, properties]:
        require(report["examined"] == report["paths"] == total and report["calendar"] == plan,
                report)
        require(report["first"] == 2 and report["last"] == len(plan["events"]), report)
        if good == "good.xum":
            require(report["activations"]["17"] == 16, report)
    for opts, expected_count, kind in [([good, "--equiv"], failures[0], "equivalence"),
                                       ([], failures[1], "assertion")]:
        failed = verify("counterexample", *opts, bad, *scope)
        diff = failed["witness"]
        require(failed["failed_paths"] == expected_count and failed["examined"] == total, failed)
        require((diff["step"], diff["pin"], diff["kind"]) == (step, signal, kind), diff)
        inputs = diff["inputs"]
        require(len(inputs) == step, diff)
        if signal == "q":
            initial, patch = inputs[3]["data"], inputs[5]["data"]
            require(diff["difference"] == 2 and diff["actual"] == patch, diff)
            if opts:
                require(diff["expected"] == (initial & 2 | patch & 1), diff)
            else:
                require(diff["expected"] == initial and diff["mask"] == 2, diff)
        else:
            require(inputs[16]["take"] == 0 and diff["actual"] == inputs[11]["d"] and
                    diff["expected"] == inputs[9]["d"] and diff["difference"] != 0, diff)
        save(root, "report.json", failed)
        (root / "plan.json").unlink()
        for candidate, status, same in [(bad, "failed", True), (equivalent, "sampled", False)]:
            reply = verify(status, "replay", *opts, candidate, "--report", "report.json")
            require(reply["reproduced"] is same and reply["steps"] == step, reply)
        save(root, "plan.json", plan)
        print(good, kind, expected_count, "/", total, "failed; first event", step, signal,
              diff["expected"], "->", diff["actual"], "reproduced then repaired")


def boundaries(root, verify, plan):
    def run(spec, status, *options):
        save(root, "plan.json", spec)
        return verify(status, "cell.xum", "--calendar", "plan.json", *options)

    collide = deepcopy(plan)
    collide["events"] = collide["events"][:6]
    last = collide["events"][-1]
    last["inputs"].update(r=0, fetch=1, mask=[0, 2])
    last["expect"] = {"q": "inputs.4.data"}
    result = run(collide, "counterexample")
    require(result["failed_paths"] == 16 and result["paths"] == 32, result)
    witness = result["witness"]
    require(witness["step"] == 6 and witness["inputs"][-1]["mask"] == 2 and
            witness["code"] == "E_RAM_COLLISION", witness)
    save(root, "report.json", result)
    require(verify("failed", "replay", "cell.xum", "--report", "report.json")["reproduced"],
            "missing collision")
    last["assume"] = dict(mask=0)
    require(run(collide, "bounded")["paths"] == 16, "zero write should not collide")
    last["assume"] = dict(mask=1)
    require(run(collide, "uncovered")["paths"] == 0, "impossible assumption")
    partial = deepcopy(plan)
    partial["events"][3]["inputs"]["mask"] = 1
    partial["events"][6].update(expect={"q": "inputs.6.data"}, mask={"q": 1})
    run(partial, "bounded")
    partial["events"][6]["mask"]["q"] = 3
    require(run(partial, "unknown")["unresolved"]["known"] == 1, "unknown high bit")
    run(plan, "timeout", "--timeout", "0.000000001")
    run(plan, "error", "--target", "sv")
    run(plan, "bounded")
    print("Collision/retry, assumptions, unknown bits, timeout, input correction: matched")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        for f in [*HERE.glob("*.xum"), *(HERE / "queue").glob("*.xum")]:
            copy(f, root / f.name)
        cell = json.loads((HERE / "cell.json").read_text())
        queue = json.loads((HERE / "queue/plan.json").read_text())
        runtime = dict(runtime=()) if args.static_orc else {}
        independent(isolated_run(root, compiler, **runtime), cell)
        verify = sandbox(root, compiler)
        check(root, verify, cell, "cell.xum", "overwrite.xum", "cell.xum", (8, 8), 7, "q")
        check(root, verify, queue, "good.xum", "bad.xum", "equivalent.xum", (16, 12), 17, "dout")
        for i in (9, 11):
            queue["events"][i]["assume"] = {"d": 1}
        save(root, "plan.json", queue)
        same = verify("counterexample", "good.xum", "--equiv", "bad.xum", "--calendar", "plan.json")
        require(same["paths"] == 2 and same["witness"]["step"] == 19, same)
        verify("bounded", "bad.xum", "--calendar", "plan.json")
        queue["events"][16]["assume"] = {"take": 1}
        save(root, "plan.json", queue)
        verify("uncovered", "good.xum", "--calendar", "plan.json")
        boundaries(root, verify, cell)


if __name__ == "__main__":
    main()
