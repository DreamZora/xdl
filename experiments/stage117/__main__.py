"""Replay the public join and merge contracts against identical independent inputs."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.axi_lite.replay import simulation
from experiments.baselines.runner import check_fault
from experiments.rtl_map.audit import require
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage13.hardware import logic
from experiments.stage46a.hardware import hardware
from experiments.stage97.components.state.traffic import dispatch
from .cases import leaf

HERE = Path(__file__).resolve().parent
STD = HERE.parents[1] / "stdlib"
FAULTS = {
    "unpaired": ("join", "drive valid_out = valid", "drive valid_out = full_b",
                 (2, "after", "valid_out", 0, 1)),
    "miss_refill": ("join", "drive ready_b = load_b", "drive ready_b = !full_b",
                    (4, "before", "ready_b", 1, 0)),
    "reversed": ("join", "cat(saved_a, saved_b)", "cat(saved_b, saved_a)",
                 (3, "after", "data_out", 1540, 1030)),
    "preempt": ("merge", "!choose_b : choose_b", "!choose_b : prefer_b",
                (3, "before", "data_out", 4, 6)),
    "mislabel": ("merge", "drive source_b = choose_b", "drive source_b = 0",
                 (2, "before", "source_b", 1, 0)),
    "double_take": ("merge", "drive ready_b = ready_out & (choose_b | !valid_a)",
                    "drive ready_b = ready_out", (4, "after", "ready_b", 0, 1)),
}


def build(work, compiler, family, case, original=False):
    file = case.name + ".xum"
    text = (HERE / file).read_text()
    roots = ["lib"]
    if case.name == "dispatch":
        if original:
            text = (HERE.parent / "stage108" / file).read_text()
            roots = [HERE.parent / "stage97/components/lib", HERE.parent / "stage108/lib"]
        elif family == "std":
            text = text.replace("import trial.flow as streams\n", "").replace("streams.", "flow.")
        else:
            roots.append(STD)
    else:
        text = edit(text, "import trial.flow", f"import {family}.flow")
    (work / file).write_text(text)
    cmd = [compiler, file]
    for root in roots:
        cmd.extend(("--library-root", root))
    for name, value in case.params.items():
        cmd.extend(("-P", f"{name}={value}"))
    return cmd


def graph(case, family, original):
    p = case.params
    children = {}
    if case.name == "pair_words":
        children["pair"] = f"{family}$flow$$join$A${p['A']}$B${p['B']}"
    elif case.name == "alternate":
        children["winner"] = f"{family}$flow$$merge$W${p['W']}"
    else:
        w, b = p["W"], p["P"]
        children = dict(
            winner=f"{family}$flow$$merge$W${w}",
            pair=f"{family}$flow$$join$A${w+1}$B${b}",
            copies=f"std$flow$$broadcast$N$2$W${1+w+b}")
        if original:
            children.update(winner=f"trial$arb$$round_robin$W${w}",
                            pair=f"trial$queues$$join2$A${w+1}$B${b}",
                            copies=f"trial$flow$$broadcast$N$2$W${1+w+b}")
    return {case.name: children, **{symbol: {} for symbol in children.values()}}


def run_case(work, compiler, jit, family, case, original=False, fault=None):
    cmd = build(work, compiler, family, case, original)
    expected = graph(case, family, original)
    raw = success(invoke(work, cmd, "--emit", "netmap"))
    (work / "map.json").write_text(raw)
    mapping = json.loads(raw)
    check_hierarchy(mapping["definitions"], expected)
    if not original:
        for site, symbol in expected[case.name].items():
            if site != "copies":
                leaf_name = "merge" if site == "winner" else "join"
                path = mapping["definitions"][symbol]["source"]
                require(path == f"lib/{family}/{leaf_name}.xum", path)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    status = {}
    for engine, exe in (("interpreter", compiler), ("orc", jit)):
        tool = [exe, *cmd[1:]]
        if engine == "orc" and max(case.outputs.values()) > 128:
            err = invoke(work, tool, "--sim", "vectors.jsonl", "--engine", engine)
            require(err.returncode == 1 and "E_TARGET" in err.stderr
                    and "129 bits" in err.stderr and not err.stdout, err.stderr)
            status[engine] = "E_TARGET"
        elif fault:
            check_fault(invoke(work, tool, "--sim", "vectors.jsonl", "--engine", engine),
                        tool, case, fault)
        else:
            simulation(work, tool, engine, case.vectors)
            status[engine] = len(case.vectors)

    costs = hardware(work, cmd, case, expected, fault)
    if fault:
        return fault
    mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
    paths = {}
    for upstream in ("ready_a", "ready_b", "ready_arg"):
        if upstream not in case.outputs:
            continue
        for downstream in ("ready_out", "ready_unit", "ready_log"):
            if downstream in case.inputs:
                ports = mapped["ports"]
                alias = dict(ports, ready_out=ports[downstream], ready_in=ports[upstream])
                depth = logic(dict(mapped, ports=alias))["ready_depth"]
                require(depth is not None, (upstream, downstream))
                paths[f"{downstream}->{upstream}"] = depth
    if case.name == "dispatch":
        # One priority bit, two full bits and one pair, two acks and one copy.
        bits = 2 * case.outputs["data_log"] + 5
    elif case.name == "alternate":
        bits = 1
    else:
        bits = case.outputs["data_out"] + 2
    require(all(cost["flops"] == bits for cost in costs.values()), (bits, costs))
    return dict(simulation=status, costs=costs, gates_ready_depth=paths)


def run(compiler, jit, root):
    family = "std" if (root / "std/flow.xum").is_file() else "trial"
    report = dict(key=family + ".flow", cases={}, faults={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(root, work / "lib")
        for case, counts in (leaf(1, 1), leaf(3, 5), leaf(8, 8), leaf(9, 5), leaf(65, 64),
                             leaf(1), leaf(3), leaf(8), leaf(17), leaf(129), dispatch(8, 5)):
            entry = dict(counts=counts)
            if case.name == "dispatch":
                entry["old"] = run_case(work, compiler, jit, family, case, original=True)
            entry["new"] = run_case(work, compiler, jit, family, case)
            report["cases"][case.key] = entry
        for label, (component, old, new, fault) in FAULTS.items():
            path = work / "lib" / family / f"{component}.xum"
            original = path.read_text()
            path.write_text(edit(original, old, new))
            case, _ = leaf(8, 8) if component == "join" else leaf(8)
            report["faults"][label] = run_case(work, compiler, jit, family, case, fault=fault)
            path.write_text(original)
            simulation(work, build(work, compiler, family, case), "interpreter", case.vectors)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    opts = parser.parse_args()
    print(json.dumps(run(opts.compiler.resolve(strict=True), opts.orc.resolve(strict=True),
                         opts.library_root.resolve(strict=True)), indent=2))
