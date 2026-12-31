"""Separate the absolute-difference comparator choice from register grouping."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage6a.oracle import vectors_text, verify_trace
from ..stage7a.runner import invoke, success
from ..stage30a.net import TARGETS
from . import HERE
from .edit.__main__ import EDIT, design, hardware

ORDERS = {
    "direct": ("src.data < stored ? stored -% src.data : src.data -% stored",
               "src.data >= stored ? src.data -% stored : stored -% src.data"),
    "record": ("(src.data >= held.data) ? (src.data -% held.data) : (held.data -% src.data)",
               "(src.data < held.data) ? (held.data -% src.data) : (src.data -% held.data)"),
}


def run(work, compiler):
    case = design(5, 65, True)
    (work / "pipeline.xum").write_text((HERE / "pipeline.xum").read_text())
    (work / "stim.jsonl").write_text(vectors_text(case))
    leaf = "slot$W$65"
    graph = {"pipeline": {f"u$gen${i}": leaf for i in range(5)}, leaf: {}}
    cmd = [compiler, "pipeline.xum", "--lib", "slot.xum", "-P", "W=65", "-P", "N=5"]
    results = {}
    with ThreadPoolExecutor(2) as pool:
        pending = []
        for arm, (old, new) in ORDERS.items():
            original = (EDIT / arm / "final.xum").read_text()
            if original.count(old) != 1:
                raise ValueError(arm)
            (work / "slot.xum").write_text(original.replace(old, new))
            verify_trace(case, success(invoke(work, cmd, "--sim", "stim.jsonl")))
            results[arm] = {}
            for target in TARGETS:
                code = success(invoke(work, cmd, "--emit", target))
                future = pool.submit(hardware, work / f"{arm}-{target}", case, graph, target, code)
                pending.append((arm, target, future))
        for arm, target, future in pending:
            results[arm][target] = future.result()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-96-") as tmp:
        print(json.dumps(run(Path(tmp), args.compiler.resolve(strict=True)), indent=2))


if __name__ == "__main__":
    main()
