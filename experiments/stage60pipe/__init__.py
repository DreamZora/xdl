"""Independent inputs and two Yosys views of the same stalled TagPipe."""
from collections import Counter
import json
from pathlib import Path
from shutil import copyfile, copytree

from ..stage54bind import require, run
from ..stage54bind.trials import digest
from ..stage58 import EXAMPLE, FAULTS, HERE as STAGE58, logical, predict, stimulus
from ..stage58.fixtures import mutate

HERE = Path(__file__).resolve().parent
TOP = "Tagged"
CASES = ("original", *FAULTS[TOP])
EVENTS = 4100
LINKS = [["clk", "pipe.physical.CK"], ["rst", "pipe.physical.CLR"], ["ce", "pipe.physical.EN"],
         ["d", "pipe.physical.D"], ["tag", "pipe.physical.TAG"],
         ["pipe.physical.Q", "q"], ["pipe.physical.TAG_Q", "tag_q"]]


def vectors():
    rows = list(stimulus(TOP))
    require(len(rows) == EVENTS, "unexpected event count")
    return "".join(json.dumps(dict(inputs=r, expect=logical(TOP, w))) + "\n"
                   for r, w in zip(rows, predict(TOP, rows), strict=True))


def expected(case):
    rows = list(stimulus(TOP))
    fault = "" if case == "original" else case
    misses = 0
    first = None
    for i, (wanted, actual) in enumerate(zip(predict(TOP, rows), predict(TOP, rows, fault), strict=True), 1):
        if wanted != actual:
            misses += 1
            if first is None:
                for port, bit in logical(TOP, wanted).items():
                    value = logical(TOP, actual)[port]
                    if value != bit:
                        first = dict(event=i, port=port, expected=str(bit), actual=str(value))
                        break
    return misses, first


def inventory(case):
    if case == "free_run":
        return {"$_SDFF_PP0_": 2, "$_SDFF_PP1_": 2}
    n = 1 if case == "early" else 2
    cells = {"$_SDFFE_PP0P_": n, "$_SDFFE_PP1P_": n}
    if case == "blocked_reset":
        cells["$_AND_"] = 1
    return cells


def contract(case, view, model_digest):
    result = dict(format="xumi-replay-v1", top=TOP, inputs=dict(clk=1, rst=1, ce=1, d=1, tag=1),
                  outputs=dict(q=1, tag_q=1), clocks=dict(clk="rising"), events=EVENTS, warmup=0,
                  links=[], cells=inventory(case))
    if view == "leaf":
        model = dict(sources=["LabTagged.v"], defines=[], files={"LabTagged.v": model_digest})
        result.update(links=LINKS, cells=dict(LabTagged=1), model=model)
    return result


def build(compiler, folder, case):
    """Compare the exact inputs to stage 58, without depending on its compiled artifacts."""
    original = json.loads((STAGE58 / "results.json").read_bytes())["results"][TOP][case]
    local = copytree(EXAMPLE / "local", folder / "local")
    copyfile(EXAMPLE / "Tagged.xum", folder / "Tagged.xum")
    model = mutate(local, TOP, "" if case == "original" else case)
    run(compiler, "--extension", "local", "--emit", "extension-lock", "-o", "package.lock", cwd=folder)
    package = json.loads((folder / "package.lock").read_bytes())["packages"]["local.stages"]["files"]
    require(package == original["package"] and digest(folder / "Tagged.xum") == original["source"],
            "different stage 58 inputs")
    args = [compiler, "Tagged.xum", "--extension", "local", "--extension-lock", "package.lock",
            "--device", "lab"]
    require(digest(folder.parent / "vectors.jsonl") == original["trace"], "different stage 58 trajectory")
    trace = run(*args, "--events", "../vectors.jsonl", "--batch-size", "7", cwd=folder).splitlines()
    require(json.loads(trace.pop()) == dict(status="ok", events=EVENTS, checked=EVENTS, engine="interpreter")
            and len(trace) == EVENTS, "incomplete logical check")
    run(*args, "--emit", "v", "-o", "bound.v", cwd=folder)
    for view, mode in (("flat", ""), ("leaf", "-lib")):
        # Preserve the named primitive boundary only in the second view.
        run("yosys", "-qp", f"read_verilog {mode} local/LabTagged.v; read_verilog bound.v; "
            f"synth -flatten -top Tagged; delete t:$scopeinfo; check -assert; write_json {view}.json",
            cwd=folder)
        design = json.loads((folder / (view + ".json")).read_bytes())["modules"][TOP]
        plan = contract(case, view, digest(model))
        require(Counter(c["type"] for c in design["cells"].values()) == plan["cells"],
                f"unexpected mapped cells in {case}/{view}")
        (folder / (view + ".plan.json")).write_text(json.dumps(plan, sort_keys=True, indent=2) + "\n")
