"""Replay the independent host against four unmodified exports and flattened netlists."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage7d.measure import digest
from ...stage8b.system_hw.bench import replay
from ...syntax.verify_rtl import run, yosys_read
from ..engine.hardware import TARGETS, check_storage
from . import TOP, DEBUG, GRAPH, INPUTS, OUTPUTS


def verify(work, command, rows, jobs):
    ports = SimpleNamespace(name=TOP, inputs=dict(clk=1, **INPUTS), outputs=OUTPUTS)
    case = SimpleNamespace(rows=rows, ports=ports)

    def one(fmt):
        with TemporaryDirectory(dir=work) as tmp:
            path = Path(tmp)
            rtl = fmt in ("sv", "v")
            source = path/(f"input.{fmt}" if rtl else "input.il")
            source.write_text(success(invoke(work, command, "--emit", fmt, timeout=120)))
            read = yosys_read(fmt, "input") if rtl else "read_rtlil input.il"
            collect = "proc; memory_share; memory_collect; opt_clean" if rtl else "write_verilog -noattr raw.v"
            run(path, "yosys", "-q", "-p",
                f"{read}; hierarchy -check -top {TOP}; design -save original; {collect}; "
                "check -assert; write_json hierarchy.json; design -load original; "
                f"synth -top {TOP} -flatten -noabc; check -assert; scc -expect 0; "
                "select -assert-none t:$mem*; write_verilog -noattr mapped.v", timeout=600)
            raw = json.loads((path/"hierarchy.json").read_bytes())["modules"]
            check_hierarchy(raw, GRAPH, netlist=True)
            check_ports(raw[TOP], ports.inputs, ports.outputs)
            connections = raw[TOP]["cells"]["engine"]["connections"]
            for pin in ("clk", "rst", *DEBUG):
                if connections[pin] != raw[TOP]["ports"][pin]["bits"]:
                    raise ValueError(f"{fmt}: altered engine pin {pin}")
            bits = check_storage(raw["ConvEngine"], fmt == "gates")
            replay(source if rtl else path/"raw.v", case)
            replay(path/"mapped.v", case)
            print(fmt, "raw and mapped PASS", flush=True)
            return dict(sha256=digest(source), engine_storage_bits=bits, observations_per_run=2*len(rows)-1)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return dict(zip(TARGETS, pool.map(one, TARGETS)))
