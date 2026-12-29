"""Verify both source dialects and both RTLIL paths against the same reference."""
import json

from ...stage8b.system_hw.bench import replay
from ...syntax.verify_rtl import run, yosys_read
from .project import FORMATS, build


def export(work, args):
    paths = {}
    for target in (*FORMATS, "netmap"):
        suffix = dict(sv="sv", v="v", rtlil="il", gates="gates.il", netmap="json")[target]
        paths[target] = f"input.{suffix}"
        build(work, args, "--emit", target, "-o", paths[target])
    verify = ["--verify-map", paths["netmap"]]
    for target in FORMATS:
        verify.extend(["--verify-" + target, paths[target]])
    build(work, args, *verify)
    return paths


def hardware(work, paths, case):
    records = {}
    for target in FORMATS:
        src = paths[target]
        rtl = target in {"sv", "v"}
        read = yosys_read(target, "input") if rtl else f"read_rtlil {src}"
        raw = "" if rtl else "write_verilog -noattr raw.v;"
        run(work, "yosys", "-q", "-p",
            f"{read}; hierarchy -check -top engine; {raw} synth -top engine -flatten -noabc; "
            "check -assert; scc -expect 0; select -assert-none t:$mem*; "
            "tee -o stats.json stat -json; write_verilog -noattr netlist.v",
            timeout=600)
        cells = json.loads((work / "stats.json").read_text())["design"]["num_cells_by_type"]
        cells.pop("$scopeinfo", None)
        for stage in (src if rtl else "raw.v", "netlist.v"):
            try:
                replay(work / stage, case)
            except ValueError as exc:
                raise ValueError(f"{target}/{stage}: {exc}") from exc
        records[target] = dict(bytes=(work / src).stat().st_size, mapped_cells=sum(cells.values()),
                               flops=sum(n for k, n in cells.items() if "DFF" in k),
                               cells=cells, raw_samples=len(case.rows), mapped_samples=len(case.rows))
    return records
