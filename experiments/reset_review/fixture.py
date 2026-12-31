"""Two R8 firmware variants. All functional Xumi comes from the original project."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from ..r8 import generate
from ..r8.hardware.pins import INPUTS as BOARD, OUTPUTS, TOP
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage8b.system import image_text
from ..syntax.verify_rtl import run

HERE = Path(__file__).parent
IMAGES = {
    "off": ("collision.hex", "32678639bfdeda4f698e351c01a7db07e75b24bb50f8b35c03e6d499fade27f0"),
    "handoff": ("response.hex", "5a9edd6b774dedeb2aff4b82faa435cb2c33ade2d0f6c1838d047c4e1347f295"),
}
INPUTS = BOARD | dict(scan=1, scan_addr=8)
DMA = dict(busy=1, d_arvalid=1, d_arready=1, d_rvalid=1, d_rready=1,
           d_wvalid=1, d_wready=1, d_bvalid=1, d_bready=1, d_bresp=2)
SERIAL = dict(valid=1, payload_io=8, take=1)
PINS = OUTPUTS | generate.PROBES | DMA | dict(space=1) | SERIAL


@dataclass(frozen=True)
class Case:
    name: str
    cut: int
    resume: int
    mode: str = "off"
    external: bool = False
    early: bool = False

    @property
    def cycles(self):
        return 1000 if self.external else 3000


CASES = (
    Case("warm-full", 173, 251),
    Case("warm-frame", 173, 147),
    Case("external-full", 171, 251, external=True),
    Case("external-frame", 171, 147, external=True),
    Case("external-first", 171, 147, external=True, early=True),
    Case("warm-response", 241, 217, "handoff"),
)


class Stimulus:
    """pre and post are indices of samples immediately around each system edge."""

    def __init__(self, case):
        self.case = case
        self.events, self.pre, self.post, self.scans = [], [], [], []

        def scan():
            # Borrow the combinational read port with both clocks held.
            self.scans.append(len(self.events))
            last = self.events[-1]
            for word in range(256):
                self.events.append(last | dict(scan=1, scan_addr=word))
            self.events.append(last)

        for n in range(case.cycles):
            for level in (0, 1):
                tick = n * 2 + level
                io = max(tick - 1, 0) // 2 % 2 if n < 16 or n >= case.resume else 0
                reset = case.external and tick >= 2*case.cut+1
                event = dict(sys_clk=level, io_clk=io, rst_n=int(tick != 0 and not (reset and n == case.cut)),
                             gpio_i=int(reset), scan=0, scan_addr=0)
                if level and n == case.cut and case.early:
                    self.events.append(event | dict(sys_clk=0, io_clk=0))
                (self.post if level else self.pre).append(len(self.events))
                self.events.append(event)
            if n in (case.cut-1, case.cut, case.cycles-1):
                scan()


def rebuild(work):
    """Reassemble both flat images with LLVM. No linker is needed for this PC-relative text."""
    for name, (file, _) in IMAGES.items():
        define = ["-DLAST_RESPONSE"] if name == "handoff" else []
        run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32",
            "-mno-relax", *define, "-c", HERE.resolve()/"restart.S", "-o", "boot.o")
        if "There are no relocations" not in run(work, "llvm-readelf", "-r", "boot.o"):
            raise ValueError("unexpected firmware relocation")
        run(work, "llvm-objcopy", "-O", "binary", "-j", ".text", "boot.o", "code.bin")
        image = image_text((work/"code.bin").read_bytes().ljust(1024, b"\0"))
        if image != (HERE/file).read_text():
            raise ValueError(f"assembly differs from {file}")


def project(work, mode, fault=None):
    args = generate.materialize(work, mode=mode, debug=True)
    name, pin = IMAGES[mode]
    rom = (HERE/name).read_bytes()
    if sha256(rom).hexdigest() != pin:
        raise ValueError(f"unexpected {name}")
    (work/"code.hex").write_bytes(rom)
    top = work / args[0]
    ports = generate.ports(DMA | dict(space=1), " @sys") + ",\n" + generate.ports(SERIAL, " @serial")
    text = edit(top.read_text(), "    in gpio_i:", ports + ",\n    in gpio_i:")
    drives = "".join(f"        drive {p} = machine.{p}\n" for p in DMA)
    text = edit(text, "        drive gpio_o =", drives + "        drive space = bytes.ready\n        drive gpio_o =")
    text = edit(text, "        drive uart_tx =", """        drive valid = bytes.valid
        drive payload_io = bytes.data
        drive take = transmitter.ready_in
        drive uart_tx =""")
    if fault == "store":
        ram = top.with_stem("SharedRam")
        ram.write_text(edit(ram.read_text(), "store & !warm_reset", "store"))
    elif fault == "serial":
        text = edit(text, "data_in = bytes.data", "data_in = bytes.data ^ 1")
    elif fault is not None:
        raise ValueError(fault)
    top.write_text(text)
    path = work/"project.json"
    manifest = json.loads(path.read_bytes())
    manifest["images"]["CODE"]["sha256"] = pin
    manifest["sources"] = {p.name: digest(p) for p in work.glob("*" + top.suffix)}
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")
    return args
