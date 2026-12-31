"""Repeated dual-clock boards with separate firmware / RAM observations."""
import json
from pathlib import Path
from struct import unpack

from ..r8 import generate, firmware
from ..r8.hardware import pins
from ..stage5.runner import edit
from ..stage7d.long_session import encode


def fabric(n, swap=False):
    ports = ["in sys_clk: clock", "in io_clk: clock", "in rst_n: reset", "in scan: bit @sys"]
    syncs, calls, logic, serial = [], [], [], []
    for i in range(n):
        ports.extend((f"in pin{i}: bit @async", f"in addr{i}: uint[8] @sys",
                      f"out ram{i}: uint[32] @sys", f"out rom{i}: uint[32] @sys",
                      f"out tx{i}: bit @serial", f"out gpio{i}: bit @sys", f"out wd{i}: bit @sys"))
        other = 1-i if swap and i in (0, 1) else i
        syncs.append(f"        sync_level pad{i} = pin{i}")
        calls.append(f"        inst board{i} = R8Top(sys_clk = sys_clk, io_clk = io_clk,"
                      f" rst_n = rst_n, gpio_i = pad{i}, scan = scan, scan_addr = addr{other})")
        logic.extend((f"        drive ram{i} = scan ? board{i}.probe_ram : 0",
                      f"        drive gpio{i} = board{i}.gpio_o",
                      f"        drive wd{i} = board{i}.wd_reset",
                      f"        drive rom{i} = scan ? board{i}.probe_rom : 0"))
        serial.append(f"        drive tx{i} = board{i}.uart_tx")
    return "\n".join(["module Boards(", "    " + ",\n    ".join(ports), ") {",
                      "    domain sys = rising(sys_clk) reset async_sync low(rst_n)",
                      "    domain serial = rising(io_clk) reset async_sync low(rst_n)",
                      "    sync sys {", *syncs, *calls, *logic, "    }", "    sync serial {", *serial, "    }", "}", ""])


def materialize(work, n):
    generate.materialize(work)
    p = work / "R8Top.xum"
    # Only a root may own an asynchronous input. Move the GPIO synchronizer
    # to the wrapper and expose the existing, read-only scan interface.
    text = edit(p.read_text(), "in gpio_i: bit @async,", """in gpio_i: bit @sys,
    in scan: bit @sys, in scan_addr: uint[8] @sys, out probe_ram: uint[32] @sys, out probe_rom: uint[32] @sys,""")
    text = edit(text, "sync_level pad = gpio_i", "let pad = gpio_i")
    text = edit(text, "scan = 0, scan_addr = 0", "scan = scan, scan_addr = scan_addr")
    text = edit(text, "drive gpio_o =", """drive probe_ram = machine.probe_ram
        drive probe_rom = machine.probe_rom
        drive gpio_o =""")
    p.write_text(text)
    (work / "project.json").unlink()
    (work / "Boards.xum").write_text(fabric(n))
    libs = sorted(p.name for p in work.glob("*.xum") if p.stem != "Boards")
    return dict(version=1, top="Boards.xum", libs=libs, images=dict(CODE="code.hex", DATA="data.hex"),
                events="run.jsonl")


def reference():
    return json.loads(Path(pins.__file__).with_name("results.json").read_text())["observed"]


def external():
    """Recreate every sample from the independent pin-only hardware archive."""
    known = reference()
    tx = [1] * known["observations"]
    for byte, begin in zip(pins.MESSAGE, known["starts"], strict=True):
        frame = "0" + f"{byte:08b}"[::-1] + "1"
        tx[begin:begin+10*pins.BIT] = [int(b) for b in frame for _ in range(pins.BIT)]
    pad = 0
    for t, bit in enumerate(tx):
        inputs = dict(sys_clk=t % 2, io_clk=((t+1)//2) % 2, rst_n=int(t > 0), gpio_i=pad)
        pad = int(known["gpio"][0] <= t < known["gpio"][1])
        wd = int(known["watchdog"][0] <= t < known["watchdog"][1])
        after = dict(gpio_o=pad, gpio_oe=pad, wd_reset=wd, done=int(t >= known["done"]),
                     uart_tx=bit, fault=0)
        yield inputs, after


def vectors(n):
    # Offset the addresses to distinguish neighboring boards during reset.
    ram = unpack("<256I", firmware.data())
    rom = unpack("<256I", firmware.image())
    for t in range(256):
        inputs = dict(sys_clk=0, io_clk=0, rst_n=0, scan=1)
        expected = {}
        for i in range(n):
            addr = (t+i) % 256
            inputs.update({f"pin{i}": 0, f"addr{i}": addr})
            expected.update({f"ram{i}": ram[addr], f"rom{i}": rom[addr], f"tx{i}": 1,
                             f"gpio{i}": 0, f"wd{i}": 0})
        yield encode(dict(inputs=inputs, expect=expected)) + "\n"
    # Run actual firmware through watchdog restart and both GPIO edges.
    for t, (inputs, after) in enumerate(external()):
        level = inputs.pop("gpio_i")
        inputs["scan"] = 0
        expected = {}
        for i in range(n):
            inputs.update({f"pin{i}": level, f"addr{i}": 0})
            expected.update({f"tx{i}": after["uart_tx"], f"gpio{i}": after["gpio_o"],
                             f"wd{i}": after["wd_reset"], f"ram{i}": 0, f"rom{i}": 0})
        yield encode(dict(inputs=inputs, expect=expected)) + "\n"
        if t == 480:
            return
