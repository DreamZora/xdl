"""Price a shared broadcast against explicit dispatch and measurement designs."""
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
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage46a.hardware import hardware
from experiments.stage97.additions.scatter import oracle
from experiments.stage97.components.state.traffic import dispatch
from experiments.stage109.broadcast import vectors

HERE = Path(__file__).resolve().parent
SCATTER = HERE.parent / "stage97/additions/scatter"
COMPONENTS = HERE.parent / "stage97/components"
FAULTS = {
    "skip_last_sink": ("waiting == 0", "!bit_at(waiting, 0)", (3, "before", "ready_in", 0, 1)),
    "repeat_copy": ("repeat(push, N) | waiting", "repeat(push, N) | pending",
                    (3, "after", "valid_a", 0, 1)),
    "no_replacement": ("waiting == 0", "pending == 0", (5, "before", "ready_in", 1, 0)),
}


def split(w):
    rows = [(inputs, after, before or after) for inputs, before, after in vectors(w)]
    inputs = dict(clk=1, rst=1, valid_in=1, data_in=w, ready_a=1, ready_b=1)
    outputs = dict(ready_in=1, valid_a=1, data_a=w, valid_b=1, data_b=w)
    accepted = 0
    delivered, cancelled = [0, 0], [0, 0]
    for i, (pins, _, before) in enumerate(rows):
        if not i:
            continue
        accepted += int(not pins["rst"] and pins["valid_in"] and before["ready_in"])
        for j, dest in enumerate("ab"):
            if before["valid_" + dest]:
                if pins["rst"]:
                    cancelled[j] += 1
                elif pins["ready_" + dest]:
                    delivered[j] += 1
    require(all(done + drop == accepted for done, drop in zip(delivered, cancelled)), "unpaid copy")
    return (Case("split", dict(W=w), inputs, outputs, rows),
            dict(accepted=accepted, delivered=delivered, cancelled=cancelled))


def group(n, w):
    inputs, outputs = oracle.ports(n, w)
    events, counts = oracle.trace(n, w)
    rows = []
    for (pins, before), (high, after) in zip(events[::2], events[1::2], strict=True):
        require(pins["clk"] == 0 and high == dict(pins, clk=1), "unexpected sampling edge")
        # The common synchronous bench skips the undefined first pre-reset state.
        pre, post = [{k: int(value, 2) for k, value in phase.items()}
                     for phase in (before if rows else after, after)]
        rows.append(({k: v for k, v in pins.items() if k != "clk"}, post, pre))
    return Case("sample_group", dict(N=n, W=w), inputs, outputs, rows), counts


def project(case, family, reference):
    w = case.params["W"]
    children = {}
    roots = []
    if case.name == "dispatch":
        p = case.params["P"]
        roots.append(COMPONENTS / "lib")
        children.update(winner=f"trial$arb$$round_robin$W${w}",
                        pair=f"trial$queues$$join2$A${w+1}$B${p}")
        if reference:
            children["copies"] = f"trial$queues$$fork2$W${w+p+1}"
            return COMPONENTS / "state/dispatch.xum", roots, children
        site, count, width = "copies", 2, w+p+1
    elif case.name == "sample_group":
        n = case.params["N"]
        roots.append(SCATTER / "lib")
        children["gather"] = f"trial$distribution$$rendezvous$N${n}$W${w}"
        if reference:
            return HERE / "inline/sample_group.xum", roots, children
        site, count, width = "fanout", n, n*w
    else:
        site, count, width = "fanout", 2, w
    children[site] = f"{family}$flow$$broadcast$N${count}$W${width}"
    roots.append("lib")
    return HERE / f"{case.name}.xum", roots, children


def exercise(work, engines, case, family, reference=False, mutation=None):
    path, roots, children = project(case, family, reference)
    top = work / path.name
    top.write_text(path.read_text().replace("import trial.flow", f"import {family}.flow"))
    args = [path.name]
    for root in roots:
        args.extend(("--library-root", root))
    for key, value in case.params.items():
        args.extend(("-P", f"{key}={value}"))
    graph = {case.name: children, **{d: {} for d in children.values()}}
    cmd = [engines["interpreter"], *args]
    mapping = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    check_hierarchy(mapping["definitions"], graph)
    (work / "map.json").write_text(json.dumps(mapping))
    if not reference:
        symbol, = (name for name in children.values() if "$$broadcast$" in name)
        require(mapping["definitions"][symbol]["source"] == f"lib/{family}/broadcast.xum", symbol)

    (work / "vectors.jsonl").write_text(vectors_text(case))
    state = {}
    for engine, exe in engines.items():
        tool = [exe, *args]
        if engine == "orc" and max(case.outputs.values()) > 128:
            failure = invoke(work, tool, "--sim", "vectors.jsonl", "--engine", engine)
            require(failure.returncode == 1 and "E_TARGET" in failure.stderr
                    and "425 bits" in failure.stderr and not failure.stdout, failure.stderr)
            state[engine] = "E_TARGET: 425 bits"
        elif mutation:
            check_fault(invoke(work, tool, "--sim", "vectors.jsonl", "--engine", engine),
                        tool, case, mutation)
        else:
            simulation(work, tool, engine, case.vectors)
            state[engine] = len(case.vectors)
    costs = hardware(work, cmd, case, graph, mutation)
    if mutation:
        return mutation
    if case.name == "split":
        require(all(cost["flops"] == case.params["W"] + 2 for cost in costs.values()), costs)
        # Look through the final mapped netlist from both independent ready inputs.
        module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
        for name in ("ready_a", "ready_b"):
            ports = dict(module["ports"], ready_out=module["ports"][name])
            depth = logic(dict(module, ports=ports))["ready_depth"]
            require(depth is not None, name)
            state[name + "_depth"] = depth
    return dict(state=state, costs=costs)


def run(engines, root):
    family = "std" if (root / "std/flow.xum").is_file() else "trial"
    out = dict(key=f"{family}.flow", cases={}, faults={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(root, work / "lib")
        for case, counts in (split(1), split(8), split(17), dispatch(8, 5),
                             group(1, 1), group(3, 5), group(5, 17)):
            entry = dict(cycles=len(case.vectors), counts=counts)
            if case.name != "split":
                entry["reference"] = exercise(work, engines, case, family, reference=True)
            entry["candidate"] = exercise(work, engines, case, family)
            out["cases"][case.key] = entry
        leaf = work / "lib" / family / "broadcast.xum"
        original = leaf.read_text()
        case, _ = split(8)
        for name, (old, new, fault) in FAULTS.items():
            leaf.write_text(edit(original, old, new))
            out["faults"][name] = exercise(work, engines, case, family, mutation=fault)
            leaf.write_text(original)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--library-root", type=Path, default=HERE / "lib")
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True), "orc": args.orc.resolve(strict=True)}
    print(json.dumps(run(engines, args.library_root.resolve(strict=True)), indent=2))
