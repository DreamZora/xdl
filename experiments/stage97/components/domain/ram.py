"""Compare a bare read port to explicit forwarding at the iCE40 mapping boundary."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import check_ports, invoke, success
from experiments.stage8b.simulation.runner import events
from experiments.stage8b.storage import rtl
from experiments.stage8b.storage.oracle import Case, ram as model_rows
from experiments.syntax.check import packed
from experiments.syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "lib"


def pins(rows, ram, top, work, model, blocks):
    pair = SimpleNamespace(top=top, name=top, ports=ram.ports)
    ins = ram.ports[0]
    (work / "inputs.bin").write_text("".join(packed(ins, row["inputs"]) + "\n" for row in rows))
    (work / "tb.sv").write_text(rtl.bench(pair, len(rows)))
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", model, "ice.v", "tb.sv", timeout=120)
    trace = run(work, "vvp", "sim", timeout=120)
    first = rtl.compare(pair, rows, trace)
    # The second trace starts with a normal reset and a real interface sweep.
    # Its initial before sample is not checked; every subsequent observation is.
    n = len(ram.rows())
    rendered = trace.splitlines()
    after_fill = rtl.compare(pair, rows[n:], "\n".join(rendered[n*2:]))
    require(after_fill is None, f"{top}: full-write trace differs at {after_fill}")
    # The original iCE40 model initializes each DFF to zero; the RAM receives X INIT.
    # Check both contracts independently. Do not substitute zero into Xumi's oracle.
    if blocks:
        require(first is None, f"{top}: RAM difference: {first}")
    else:
        require(first == (2, "after", "q", "x" * 16, "0" * 16), f"{top}: first cold diff {first}")
    differences = 0
    for i, sample in enumerate(trace.splitlines()):
        phase = ("before", "after")[i % 2]
        expected = rows[i // 2][phase]
        if expected is None:
            continue
        bits = rtl.bits(expected["q"], ram.width)
        differences += int(bits != sample)
        device = bits if blocks else bits.replace("x", "0")
        require(sample == device, f"{top} cycle {i // 2 + 1} {phase}: want {device}, got {sample}")
    return dict(cold_first=first, cold_observations=differences)


def initialized(ram):
    # Drive a full overwrite on the real write port before any accepted read.
    actions = [row["inputs"] for row in ram.rows()]
    writes = [dict(rst=0, re=0, raddr=0, we=1, waddr=i, wdata=0xB500 + i, mask=65535)
              for i in range(ram.depth)]
    rows = list(model_rows(ram.width, ram.depth, ram.mode, actions[:1] + writes + actions[1:]))
    require(all(item["after"]["q"]["known"] == 65535 for item in rows), "incomplete initialization")
    return rows


def mapped(compiler, model, top, fmt):
    kind = "read_old" if top == "masked_read_old" else "read_new"
    source = HERE / "Forward.xum" if top == "Forward" else LIB / "trial" / (top + ".xum")
    ram = Case(kind, 16, 256)
    cold = ram.rows()
    warm = initialized(ram)
    rows = cold + warm
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [compiler, source, "--library-root", LIB, "-P", "W=16", "-P", "D=256"]
        if fmt == "rtlil":
            events(work, cmd, rows, ram.ports[1])
            # Invalid codes for depth 3 must not enable write forwarding.
            small = Case(kind, 8, 3)
            events(work, [*cmd[:4], "-P", "W=8", "-P", "D=3"], small.rows(), small.ports[1])
        success(invoke(work, cmd, "--emit", fmt, "-o", "dut.il"))
        run(work, "yosys", "-q", "-p",
            f"read_rtlil dut.il; synth_ice40 -device hx -top {top}; check -assert; "
            "write_json ice.json; write_verilog -noattr ice.v", timeout=180)
        net = json.loads((work / "ice.json").read_text())["modules"][top]
        check_ports(net, dict(clk=1, **ram.ports[0]), ram.ports[1])
        inventory = Counter(cell["type"] for cell in net["cells"].values())
        blocks = inventory["SB_RAM40_4K"]
        expected = int(fmt == "rtlil" and top != "masked_read_new")
        require(blocks == expected, f"{top} {fmt}: review changed RAM inference {inventory}")
        obs = pins(rows, ram, top, work, model, blocks)
        return dict(**obs, mode=kind, cold_cycles=len(cold), initialized_cycles=len(warm),
                    sb_ram=blocks, sb_lut4=inventory["SB_LUT4"],
                    sb_dff=sum(n for name, n in inventory.items() if name.startswith("SB_DFF")))


def probe(compiler, model):
    return {top: {fmt: mapped(compiler, model, top, fmt) for fmt in ("rtlil", "gates")}
            for top in ("masked_read_old", "masked_read_new", "Forward")}
