"""Compare registered Xumi and mapped iCE40 circuits against the same edge sequence."""
import json
from pathlib import Path

from . import BASE, COUNT, HERE, stimulus, trace
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run

BENCH = HERE.parent/"stage52pipe/bench.sv"


def interpreter(work, cmd, mode):
    path = work/"vectors.jsonl"
    with path.open("w") as out:
        for i, (rst, a, b, result) in enumerate(trace(mode)):
            row = dict(inputs=dict(rst=rst, a=a, b=b), expect=dict(result=result))
            if i:
                row["before"] = dict(result=previous)
            out.write(json.dumps(row)+"\n")
            previous = result
    rows = run(work, *cmd, "--sim", path, "--batch-size", "256").splitlines()
    require(len(rows) == COUNT+1 and json.loads(rows[-1]) ==
            dict(engine="interpreter", status="ok", samples=COUNT, checked=COUNT), "short Xumi replay")


def mapped(work, model, mode, file="net.v"):
    model = Path(model).resolve(strict=True)
    require(digest(model) == json.loads(BASE.read_bytes())["tools"]["model"], "unverified cell model")
    (work/"vectors.hex").write_text(stimulus(mode))
    run(work, "iverilog", "-g2012", "-s", "bench", "-P", f"bench.COUNT={COUNT}", "-o", "sim",
        model, BENCH, file)
    require(run(work, "vvp", "sim", timeout=120).strip() == f"PASS {COUNT}", "short mapped replay")
    return digest(work/"vectors.hex")
