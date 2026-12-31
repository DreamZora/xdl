"""Measure the already replayed netlist. Keep hierarchy metadata out of gate totals."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...round2.enable.check import logic
from ...stage8a.system_netlist import RTL
from ...stage8b.system_hw.bench import replay
from ...stage8b.system_hw.report import emit
from ...stage8b.system_hw.runner import synthesize
from ...stage8b.system_hw.structure import TOP
from . import prepare
from .paths import longest, return_flops
from .report import check_record, inputs


def verify(compiler, bus, profile, target):
    with TemporaryDirectory(prefix="xumi-r5-hw-") as tmp:
        work = Path(tmp)
        case = prepare(work, bus, profile)
        stimulus = inputs(work, bus, case)
        code, export = emit(work, compiler, case, target)
        original = work / (f"input.{target}" if target in RTL else "input.il")
        original.write_bytes(code)
        raw, mapped, yosys = synthesize(work, case, target)
        record = dict(bytes=export["bytes"], sha256=export["sha256"], raw=raw, mapped=mapped)
        top = json.loads((work / "cells.json").read_bytes())["modules"][TOP]
        record["logic"] = logic(top["cells"].values())
        record["logic"]["path"] = longest(top)
        if bus != "axi":
            record["logic"]["response"] = return_flops(top)
        del top
        check_record(bus, case, target, stimulus, record)
        before = replay(original if target in RTL else work / "raw.v", case)
        after = replay(work / "netlist.v", case)
        return stimulus, record, dict(export=export, yosys=yosys, raw_ns=before, mapped_ns=after)
