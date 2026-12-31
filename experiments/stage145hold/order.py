"""Hold the generic functions and mappings fixed; change only the reduction topology."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, session
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140mathhold.__main__ import hardware
from .oracle import meters

HERE = Path(__file__).resolve().parent


def chain(source):
    return edit(source, """    let volume = array_reduce(sum_u[N], add)
    let force_delta = array_reduce(sum_s[N], add)""", """    let amounts = sum_u[N]
    let deltas = sum_s[N]
    let amounts_q[0]: uint[S] = 0
    let deltas_q[0]: sint[S] = 0
    for j in N {
        let amounts_q[j + 1] = add(amounts_q[j], amounts[j])
        let deltas_q[j + 1] = add(deltas_q[j], deltas[j])
    }
    let volume = amounts_q[N]
    let force_delta = deltas_q[N]""")


def run(work, compiler):
    case = meters(5, 7, 4)
    top = "calibrate"
    filename = top + ".xum"
    source = (HERE / "generic" / filename).read_text()
    (work / filename).write_text(chain(source))
    write_rows(work, case[2], "in.jsonl")
    req = dict(version=1, top=filename, params=dict(N=5, W=7, G=4),
               sim="in.jsonl", emit=EMIT)
    result, = session(work, compiler, [req])
    require(result.get("trace") == expected(case[2]), result.get("diagnostic"))
    return hardware(work, top, result["artifacts"], *case)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), args.compiler.resolve(strict=True)), indent=2))
