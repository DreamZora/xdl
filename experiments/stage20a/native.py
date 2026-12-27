"""Native compiler checks. Derive the expected key, provider and alias from inputs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from ..stage17 import TARGETS
from ..stage17.check import hardware, inject, sources
from .bench import ARCHIVE, declarations, remap, require


def check(work, cmd, top, case, full):
    files = sources(work)
    old = ARCHIVE["projects"][top]
    text = {Path(p): (work / p).read_text() for p in files}
    logical, _ = remap(case, declarations(cmd, text))
    first = {name: inject(work, cmd, logical, name)["first"] for name in case.faults}
    require(first == {n: r["first"] for n, r in old["faults"].items()}, first)
    require(files == sources(work), "fault left in inputs")
    result = dict(first=first)
    if full:
        ports = SimpleNamespace(name=top, inputs=dict(clk=1, **case.inputs), outputs=case.outputs)
        with ThreadPoolExecutor(max_workers=4 if top == "Conv" else 1) as pool:
            tasks = {t: pool.submit(hardware, work, cmd, logical, ports, t) for t in TARGETS}
            costs = {t: tsk.result() for t, tsk in tasks.items()}
        for t, row in costs.items():
            for name in ("cells", "flops"):
                require(row[name] == old["hardware"][t][name], f"{top}/{t} {name}: {row}")
        result["synthesis"] = costs
    return result
