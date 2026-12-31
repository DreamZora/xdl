"""Delayed independent scan, full-rate pin sequences and a one-cycle alignment fault."""

import json
import shutil

from experiments.stage30c import oracle, vectors
from experiments.stage30c.measure import run
from xumi_tools.timing import require
from . import HERE, source


def test_data(width):
    return "".join(f"{word:x} {hit:x} {yes} {many}\n"
                   for word in vectors(width) for hit, yes, many in [oracle(word, width)])


def simulate(work, compiler, design, width, delay, broken):
    values = list(vectors(width))
    # Force a fresh low level before each edge. The first row establishes a baseline.
    stream = [dict(inputs=dict(clk=clk, req=value))
              for value in values+[0]*delay for clk in (0, 1)]
    file = design+".jsonl"
    (work/file).write_text("".join(json.dumps(row)+"\n" for row in stream))
    result = run(work, compiler, design+".xum", "--events", file, "--batch-size", "128")
    rows = [json.loads(line) for line in result.splitlines()]
    require(rows.pop() == dict(status="ok", events=len(stream), checked=0, engine="interpreter")
            and len(rows) == len(stream), "E_REPLAY", design)
    old = dict(selected=None, valid=None, multiple=None)
    for index, row in enumerate(rows, 1):
        require(row["event"] == index, "E_EVENT", index)
        actual = row["after"]
        if index%2:
            require(actual == old, "E_EARLY", index)
        elif index//2 <= delay:
            if not broken:
                require(actual == old, "E_FILL", index)
        else:
            value = values[index//2-delay-1]
            hit, yes, many = oracle(value, width)
            expected = dict(selected=hit, valid=yes, multiple=many)
            if actual != expected:
                require(broken and index == 2*(delay+1) and actual == dict(expected, multiple=1)
                        and many == 0, "E_MISMATCH", (index, expected, actual))
                return dict(event=index, vector=1, expected=expected, actual=actual)
        old = actual
    require(not broken, "E_FAULT", "early flag survived replay")
    return len(values)


def prove(work, filename, width, delay, broken):
    # Frame 1 precedes the first active edge. The result of that request is
    # visible at frame L+2. All inputs and the pre-fill state are unconstrained.
    proof = f"""read_rtlil {filename}
read_verilog reference.v check.v
chparam -set W {width} -set L {delay} Check
prep -top Check -flatten
sat -seq {delay+2} -prove-skip {delay+1} -prove mismatch 0 -timeout 45 {'-falsify' if broken else '-verify'}
"""
    script = filename+".ys"
    (work/script).write_text(proof)
    log = run(work, "yosys", "-s", script)
    (work/(filename+".log")).write_text(log)
    expected = "model found: FAIL!" if broken else "no model found: SUCCESS!"
    require(f"SAT proof finished - {expected}" in log, "E_PROOF", filename)


def replay(work, compiler, width, radix, fused, delay, fmt):
    for name in ("bench.sv", "check.v"):
        shutil.copyfile(HERE/name, work/name)
    shutil.copyfile(HERE.parent/"stage30b/reference.v", work/"reference.v")
    (work/"vectors.txt").write_text(test_data(width))
    checked = simulate(work, compiler, "Probe", width, delay, False)
    prove(work, "design.il", width, delay, False)
    (work/"Early.xum").write_text(source(width, radix, fused, early=True))
    wrong = simulate(work, compiler, "Early", width, delay, True)
    (work/"early.il").write_text(run(work, compiler, "Early.xum", "--emit", fmt))
    prove(work, "early.il", width, delay, True)
    run(work, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    run(work, "iverilog", "-g2001", "-tnull", "cells.v", "mapped.v")
    run(work, "iverilog", "-g2012", "-s", "bench", f"-Pbench.W={width}", f"-Pbench.L={delay}",
        "-o", "sim", "cells.v", "mapped.v", "bench.sv")
    require(run(work, "vvp", "sim").strip() == f"checked {checked}", "E_REPLAY", width)
    return dict(vectors=checked, first_fault=wrong, proof_frame=delay+2)
