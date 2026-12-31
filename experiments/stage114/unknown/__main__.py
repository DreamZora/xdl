"""Read partially known coordinates and compare every bit with all address completions."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage78lang.replay import bench, call, require
from ...stage92.mask.replay import FORMATS, gate_cost, simulate
from ...stage95.range.__main__ import decode
from ...stage105.unknown import __main__ as oracle

DUT = Path(__file__).resolve().parents[1] / "pick_2d.xum"


def verify(work, compiler, shape):
    r, c, w = shape
    widths = dict(words=r*c*w, row=max(1, (r-1).bit_length()), col=max(1, (c-1).bit_length()))
    outputs = dict(value=w, valid=1)
    cases = product(oracle.patterns(widths["words"]), oracle.ternary(widths["row"]),
                    oracle.ternary(widths["col"]))
    rows = [(pins, oracle.expected(*shape, *pins)) for pins in cases]
    opts = [s for name, n in zip("RCW", shape, strict=True) for s in ("-P", f"{name}={n}")]
    (work / "events").write_text("".join(oracle.event(*p) for p, _ in rows))
    text = call(work, compiler, oracle.HERE / "probe.xum", "--lib", DUT, *opts,
                "--events", "events", "--known-bits", "--batch-size", "64")
    records = list(map(json.loads, text.splitlines()))
    require(records.pop() == dict(status="ok", engine="interpreter", events=len(rows), checked=0),
            "incomplete interpreter trace")
    actual = [(decode(row["after"]["value"], w), decode(row["after"]["valid"], 1))
              for row in records]
    first = {}
    losses = {"interpreter": oracle.compare(rows, actual, first, "interpreter")}

    # Drive X directly at the design pins, without synthesizing the injection probe.
    (work / "bench.v").write_text(bench(widths, outputs, "pick_2d", len(rows)))
    (work / "rows.txt").write_text("".join("".join(p) + "\n" for p, _ in rows))
    for fmt in FORMATS:
        cost, sources = gate_cost(work, [compiler, DUT, *opts], "pick_2d", fmt, widths, outputs)
        require(cost["flops"] == 0, cost)
        for name, source in zip((fmt, fmt + ".mapped"), sources, strict=True):
            pins = (line.split() for line in simulate(work, source, "pick_2d"))
            losses[name] = oracle.compare(rows, pins, first, name)
    require(not first, (shape, first))
    return dict(inputs=len(rows), partial=sum("x" in "".join(p) for p, _ in rows),
                expected_valid=Counter(ans[1] for _, ans in rows), extra_unknown_rows=losses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = {"/".join(map(str, shape)): verify(Path(tmp), args.compiler.resolve(strict=True), shape)
                  for shape in oracle.SHAPES}
    print(json.dumps(result, indent=2))
