"""Exercise emitted netlists before and after generic synthesis."""
from collections import Counter
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import digest, run
from ..stage39c import require
from ..stage39c.hardware import READ, bench, pack
from ..stage45ai.hardware import FORMATS, replay
from . import HERE, command, design
from .oracle import rows


def mapping(style, top, params, exe):
    cmd = command(exe, top, params)
    with TemporaryDirectory() as temp:
        destination = Path(temp)
        path = HERE/style
        table = destination/"map.json"
        run(path, *cmd, "--emit", "netmap", "-o", table)
        data = json.loads(table.read_bytes())
        verify = [*cmd, "--verify-map", table]
        outputs = {}
        for fmt in FORMATS:
            source = destination/fmt
            run(path, *cmd, "--emit", fmt, "-o", source)
            outputs[fmt] = digest(source)
            require(data["outputs"][fmt]["sha256"] == outputs[fmt], fmt)
            verify.extend(["--verify-"+fmt, source])
        receipt = json.loads(run(path, *verify))
        require(receipt == dict(ok=True, top=top, verified=["map", *sorted(FORMATS)]), receipt)
        return dict(mapping=digest(table), sources=outputs)


def hardware(style, top, params, exe, fmt, source):
    d = design(top, params)
    cases = rows(top, params)
    with TemporaryDirectory() as temp:
        path = Path(temp)
        run(HERE/style, *command(exe, top, params), "--emit", fmt, "-o", path/"source")
        require(digest(path/"source") == source, "inconsistent output")
        (path/"tb.sv").write_text(bench(d))
        (path/"pins.txt").write_text("".join(pack(d.inputs, row["inputs"])+"\n" for row in cases))
        raw = "source"
        if fmt in ("rtlil", "gates"):
            run(path, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
            raw = "raw.v"
        run(path, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
        trace = replay(path, d, raw, cases)
        script = (READ.get(fmt, "read_rtlil source")+f"; synth -top {top} -flatten -noabc; "
                  "check -assert; write_verilog -noattr mapped.v; write_json cells.json")
        run(path, "yosys", "-qp", script)
        require(trace == replay(path, d, "mapped.v", cases), "synthesis changed outputs")
        cells = json.loads((path/"cells.json").read_bytes())["modules"][top]["cells"]
        counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
        require(not any("LATCH" in k for k in counts), "unexpected latch")
        ff = sum(n for k, n in counts.items() if "DFF" in k)
        report = run(path, "yosys", "-Q", "-T", "-p", "read_json cells.json; ltp -noff")
        depth = re.findall(rf"Longest topological path in {top} \(length=(\d+)\)", report)
        require(len(depth) == 1 and "Warning:" not in report, report)
        return dict(source=source, bytes=(path/"source").stat().st_size, cells=counts,
                    mapped=digest(path/"mapped.v"), trace=trace, ff=ff,
                    combinational=sum(counts.values())-ff, depth=int(depth[0]))
