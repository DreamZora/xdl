"""Compare exact pin flow and hardware of grouped and explicit connections."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.axi_lite.replay import simulation
from experiments.rtl_map.audit import require
from experiments.stage6a.oracle import vectors_text
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage13.cases import Case
from experiments.stage46a.hardware import hardware
from experiments.stage97.components.state.traffic import dispatch

HERE = Path(__file__).resolve().parent
NAMES = {"a": "left", "b": "right", "arg": "arg", "unit": "unit", "log": "log"}
ADAPTERS = ("with_source.xdl", "combine.xdl", "publish.xdl")


def ports(values):
    remapped = {}
    for pin, value in values.items():
        if pin in ("clk", "rst"):
            remapped[pin] = value
        elif pin == "arg":
            remapped["arg_data"] = value
        else:
            role, src = pin.split("_")
            remapped[f"{NAMES[src]}_{role}"] = value
    return remapped


def replay(work, compiler, root):
    flat, _ = dispatch(8, 5)
    rows = [tuple(map(ports, row)) for row in flat.vectors]
    case = Case("dispatch_links", flat.params, ports(flat.inputs), ports(flat.outputs), rows)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    cmd = [compiler, "dispatch_links.xdl", "--library-root", root]
    key = "std" if (root / "std/flow.xdl").is_file() else "trial"
    if key == "trial":
        cmd.extend(("--library-root", HERE.parents[2] / "stdlib"))
    for adapter in ADAPTERS:
        text = (HERE / adapter).read_text().replace("import trial.flow", f"import {key}.flow")
        (work / adapter).write_text(text)
        cmd.extend(("--lib", adapter))
    merge, join = f"{key}$flow$$merge$W$8", f"{key}$flow$$join$A$9$B$5"
    fan = "std$flow$$broadcast$N$2$W$14"
    graph = {
        case.name: dict(select_cmd="with_source$W$8", add_arg="combine$A$9$B$5", send_both="publish$W$14"),
        "with_source$W$8": {"select_word": merge}, "combine$A$9$B$5": {"pair": join},
        "publish$W$14": {"copies": fan}, merge: {}, join: {}, fan: {},
    }
    result = dict(steps=len(rows))
    for path in ("manual/dispatch_links.xdl", "dispatch_links.xdl"):
        (work / cmd[1]).write_text((HERE / path).read_text())
        raw = success(invoke(work, cmd, "--emit", "netmap"))
        (work / "map.json").write_text(raw)
        check_hierarchy(json.loads(raw)["definitions"], graph)
        simulation(work, cmd, "interpreter", rows)
        result[path] = hardware(work, cmd, case, graph, None)
    require(result["dispatch_links.xdl"] == result["manual/dispatch_links.xdl"], result)
    bad = (HERE / cmd[1]).read_text().replace("left -> select_cmd.a", "left -> select_cmd.b")
    bad = bad.replace("right -> select_cmd.b", "right -> select_cmd.a")
    (work / cmd[1]).write_text(bad)
    fail = invoke(work, cmd, "--sim", "vectors.jsonl")
    require(fail.returncode == 1 and "E_MISMATCH" in fail.stderr, fail.stderr)
    result["swapped"] = fail.stderr.split("E_MISMATCH: ")[1].split(" inputs=")[0]
    require(result["swapped"] == "sample 1 phase=after signal=left_ready expected=1 actual=0", fail.stderr)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--library-root", type=Path, default=HERE.parent / "lib")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(replay(Path(tmp), args.compiler.resolve(strict=True),
                                args.library_root.resolve(strict=True)), indent=2))
