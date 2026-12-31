"""Map the exact Xumi selected by the latency-bound arithmetic projects."""
import shutil

from xumi_tools.project import digest
from ..stage30c.measure import run
from ..stage41bind import HERE
from ..stage41bind.hardware import check, stimulus
from ..stage41bind.project import generate
from . import budgets


def fixed(work, lag):
    project = work/"project"
    generate(project, lag)
    for name in ("FixedPipe.xum", "mul/Mul8.xum", "events.jsonl"):
        shutil.copyfile(project/name, work/name.split("/")[-1])
    text = budgets("FixedPipe", "rst valid_in seq_in a b addend ready_out", "ready_in valid_out seq_out y")
    (work/"io.xumt").write_text(text)
    return "FixedPipe", "Mul8.xum", "STAGES"


def arithmetic(work):
    expected = stimulus(work)
    shutil.copyfile(HERE/"bench.sv", work/"bench.sv")
    run(work, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    run(work, "iverilog", "-g2001", "-tnull", "cells.v", "mapped.v")
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", "cells.v", "mapped.v", "bench.sv")
    log = run(work, "vvp", "sim")
    check(log, expected)
    (work/"trace.log").write_text(log)
    return dict(observed=len(expected), sha256={name: digest(work/name)
                for name in ("events.jsonl", "cells.v", "mapped.v", "bench.sv", "trace.log")})
