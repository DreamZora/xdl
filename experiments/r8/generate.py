"""Elaborate the R7 CPU and DMA around two explicit board clock domains."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from . import firmware
from ..example_history import ROOT as HISTORY
from ..r7 import generate as cache
from ..stage5.runner import edit
from ..stage8b.system import image_text

# This archived watchdog experiment rewrites the original synchronous registers
# and pins by source text. Keep the entire hierarchy on one revision.
EXAMPLES = HISTORY / "examples"
TOP = "R8Top"
MODES = ("off", "handoff")
STATUS = dict(pad_data=1, pad_drive=1, push=1, payload=8, reboot=1, cause=1, success=1, failure=1)
PROBES = dict(retire=1, pc=32, insn=32, rd_we=1, rd=5, rd_data=32, interrupt=1, trap=1, mcause=32,
              start=1, ack=1, irq=1, error=1, wr_fire=1, wr_data=32, wr_strb=4,
              grant_addr=32, grant_dma=1, probe_ram=32, probe_rom=32,
              mem_addr=32, mem_data=32, wmask=4, rmask=4, cause=1, push=1, payload=8)
PROBES.update({k: width for k, width in cache.soc.OUTPUTS.items() if k.startswith("cfg_") or
               k in {"next_pc", "csr_read", "csr_write", "mstatus", "mie", "mip", "mtvec",
                     "mepc", "mtval", "mscratch"}})
PROBES["cpu_fault"] = 3
SYNC = "sync rising(clk) reset high(rst) {"


def ports(pins, domain=""):
    return ",\n".join(f"    out {pin}: " + ("bit" if width == 1 else f"uint[{width}]") + domain
                       for pin, width in pins.items())


def named_domain(text, *, restart=None):
    """Specialize a synchronous R7 definition, preserving its interface widths.

    A watchdog expiration is a one-cycle synchronous state update. It is
    never routed onto the clock or the physical asynchronous reset network.
    """
    if SYNC not in text:
        if "in clk: clock" in text:
            raise ValueError("unrecognized clocked definition")
        return text
    header, body = text.split(SYNC)
    header = edit(header, "in rst: bit", "in rst_n: reset" + (", in warm_reset: bit" if restart == "port" else ""))
    header = re.sub(r"\b(?:in|out)\s+\w+:\s*(?:bit|uint\[\w+\])", r"\g<0> @core", header)
    body = body.replace("rst = rst", "rst_n = rst_n" + (", warm_reset = warm_reset" if restart else ""))
    if restart:
        reset_values = dict(re.findall(r"(?m)^\s*reg (\w+): [^=\n]+ = (\w+)\s*$", body))
        updates = re.findall(r"(?m)^\s*next (\w+) =", body)
        if not updates or sorted(updates) != sorted(reset_values):
            raise ValueError("not every state update has an explicit reset")
        body = re.sub(r"(?m)^(\s*next (\w+) =)", lambda m: f"{m[1]} warm_reset ? {reset_values[m[2]]} :", body)
        if restart != "port":
            pos = body.index("        next ")
            body = body[:pos] + f"        let warm_reset = {restart}\n" + body[pos:]
        if "write cells(" in body:
            body = edit(body, ", data, store, cat(", ", data, store & !warm_reset, cat(")
    return header + "domain core = rising(clk) reset async_sync low(rst_n)\n    sync core {" + body


def extend_control(text):
    text = edit(text, "    in busy: bit,", ports(STATUS) + ",\n    in tx_ready: bit, in pin_sync: bit,\n    in busy: bit,")
    text = edit(text, "        let allowed = full & !busy & (configure | begin_copy | clear)", """
        inst peripheral = BoardIo(
            clk = clk, rst_n = rst_n, write_req = pair & full, address = addr, word = word,
            raddr = araddr, pin_sync = pin_sync, tx_ready = tx_ready
        )
        let allowed = full & ((!busy & (configure | begin_copy | clear)) | peripheral.allowed)""")
    text = edit(text, "let readable = ", "let readable = peripheral.readable | ")
    text = edit(text, "(araddr == COMMAND) ? status : 0", "(araddr == COMMAND) ? status : peripheral.reply")
    text = edit(text, "        drive awready", "\n".join(f"        drive {p} = peripheral.{p}" for p in STATUS)
                + "\n        drive awready")
    return named_domain(text, restart="peripheral.reboot")


def extend_system(text):
    text = edit(text, "    in inject: bit,", ports(STATUS) + ",\n    in tx_ready: bit, in pin_sync: bit,\n    in inject: bit,")
    for line in ("araddr", "awaddr"):
        text = edit(text, f"slice(bridge.{line}, 31, 4) == 512", f"slice(bridge.{line}, 31, 5) == 256")
    text = edit(text, "        drive retire", "\n".join(f"        drive {p} = control.{p}" for p in STATUS)
                + "\n        drive retire")
    text = named_domain(text, restart="control.reboot")
    # Control retains the sticky watchdog cause and supplies the warm reset.
    text = edit(text, "inst control = DmaControl(\n            clk = clk, rst_n = rst_n, warm_reset = warm_reset,",
                "inst control = DmaControl(\n            clk = clk, rst_n = rst_n, tx_ready = tx_ready, pin_sync = pin_sync,")
    return edit(text, "        let warm_reset = control.reboot\n", "").replace(
        "        let cfg_read", "        let warm_reset = control.reboot\n        let cfg_read")


def root(div, debug):
    text = edit((EXAMPLES/"r8/R8Top.xdl").read_text(), "DIV: pos = 25", f"DIV: pos = {div}")
    if debug:
        text = edit(text, "    in gpio_i:", "    in scan: bit @sys, in scan_addr: uint[8] @sys,\n"
                    + ports(PROBES, " @sys") + ",\n    in gpio_i:")
        text = edit(text, "scan = 0, scan_addr = 0", "scan = scan, scan_addr = scan_addr")
        drives = "\n".join(f"        drive {p} = machine.{p}" for p in PROBES)
        text = edit(text, "        drive gpio_o =", drives.replace("machine.cpu_fault", "machine.fault")
                    + "\n        drive gpio_o =")
    return text


def materialize(work, mode="handoff", div=25, debug=False):
    """Return the exact CLI arguments relative to a self-contained project."""
    if mode not in MODES or not isinstance(div, int) or div < 2:
        raise ValueError("expected off/handoff and a UART divider of at least 2")
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    sources = {}
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        cache.materialize(base, mode, "quiet", source_root=HISTORY)
        for file in sorted(base.glob("*.xdl")):
            text = file.read_text()
            if file.stem == "DmaControl":
                text = extend_control(text)
            elif file.stem == "DmaSoc":
                text = extend_system(text)
            else:
                text = named_domain(text, restart="port")
            sources[file.stem] = text
    sources["BoardIo"] = (EXAMPLES / "r8/BoardIo.xdl").read_text()
    sources["UartTx"] = named_domain((EXAMPLES / "uart/UartTx.xdl").read_text())
    sources["Fifo2"] = named_domain((EXAMPLES / "fifo2/next.xdl").read_text())
    sources[TOP] = root(div, debug)
    libs = sorted(sources.keys() - {TOP})
    args = [TOP + ".xdl"]

    def digest(path):
        return sha256((work / path).read_bytes()).hexdigest()

    for name, text in sources.items():
        (work / (name + ".xdl")).write_text(text)
    for lib in libs:
        args.extend(["--lib", lib + ".xdl"])
    images = {}
    for key, data in [("CODE", firmware.image()), ("DATA", firmware.data())]:
        name = key.lower() + ".hex"
        (work / name).write_text(image_text(data))
        images[key] = dict(path=name, sha256=digest(name))
        args.extend(["--image", key + "=" + name])
    project = dict(version=1, top=TOP, libraries=libs, cache=mode, uart_div=div, debug=debug,
                   clocks_hz=dict(sys_clk=25000000, io_clk=12500000), images=images,
                   sources={k + ".xdl": digest(k + ".xdl") for k in sorted(sources)}, args=args)
    (work / "project.json").write_text(json.dumps(project, indent=2, sort_keys=True) + "\n")
    return args


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=MODES, default="handoff")
    parser.add_argument("--div", type=int, default=25)
    parser.add_argument("--debug", action="store_true")
    opts = parser.parse_args()
    print(" ".join(materialize(opts.out, opts.mode, opts.div, opts.debug)))
