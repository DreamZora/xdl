"""Preserve the original read-old RAM and replace only the page sizing expressions."""

from pathlib import Path

from experiments.stage5.runner import edit

from .oracle import SHAPES, trace

HERE = Path(__file__).resolve().parent
RAM = HERE.parents[3] / "examples/storage/ram.xum"


def sources():
    explicit = (HERE / "explicit.xum").read_text()
    candidate = edit(explicit, ", ROWS: pos = 3", "")
    candidate = edit(candidate, "bits(ROWS - 1)", "$bits($floor_div(N - 1, W / 8))")
    candidate = edit(candidate, " where W * ROWS >= 8 * N where W * (ROWS - 1) < 8 * N", "")
    candidate = edit(candidate, "exact_div(W, 8)", "W / 8")
    candidate = edit(candidate, "const LAST = ROWS - 1",
                     "const ROWS = $ceil_div(N, LANES)\n    const LAST = $floor_div(N - 1, LANES)")
    ram = RAM.read_text()
    return ({"Page.xum": explicit, "Ram.xum": ram},
            {"Page.xum": candidate, "Ram.xum": ram})


def cases():
    baseline, candidate = sources()
    for n, w in SHAPES:
        address, depth, rows = trace(n, w)
        # First reverse read is the last physical word: reset, writes, read.
        witness = dict(sample=depth + 2, phase="after", signal="q", actual=0,
                       expected=rows[depth + 1]["expect"]["q"])
        yield dict(name=f"page-{n}-{w}", top="Page", params=dict(N=n, W=w),
                   baseline_params=dict(N=n, W=w, ROWS=depth),
                   baseline=baseline, candidate=candidate,
                   inputs=dict(clk=1, rst=1, row=address, re=1, we=1, data=w),
                   outputs=dict(q=w), rows=rows, witness=witness)


def fault(case):
    files = case["candidate"].copy()
    files["Page.xum"] = edit(files["Page.xum"], "data & shr(mask, PAD)", "data & 0")
    return files
