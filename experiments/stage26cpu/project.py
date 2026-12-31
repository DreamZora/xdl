"""Only module references and visibility change between the flat and library projects."""
from dataclasses import dataclass
from pathlib import Path
import re

from ..r8 import generate
from ..r8.hardware.pins import INPUTS, OUTPUTS, TOP
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage8b.system import image_text
from ..syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
IMAGE = HERE / "dirty.hex"
SHA = "55953f25402cd8fad56e8b48e47e8448ec3162a880f15728f95c121f8e6d5be9"
EVENT = INPUTS | dict(scan=1, scan_addr=8)
LOCAL = {k: v for k, v in generate.cache.soc.OUTPUTS.items() if k.startswith("local_")}
TAPS = LOCAL | {k.replace("local_", "lower_"): v for k, v in LOCAL.items()}
TAPS.update({k: v for k, v in generate.cache.soc.OUTPUTS.items() if k.startswith("c_")})
PINS = OUTPUTS | generate.PROBES | TAPS

# The first member(s) listed here form the public API.
PACKAGES = {
    "soc.cpu.ops": ("Datapath", "Ops", ["Alu32", "Decode32", "Imm32", "Lane32"], []),
    "soc.cpu.core": ("Pipeline", "core", ["PipeCore32"], ["RegFile", "IrqCsr"]),
    "soc.mem.cache": ("WriteBack", "Cache", ["WordCache"], ["CacheLine"]),
    "soc.mem.store": ("Memory", "store", ["SharedRam", "BootRom"], []),
    "soc.bus.lite": ("Bus", "lite", ["AxiBridge"], []),
    "soc.dma": ("Transfer", "Dma", ["DmaControl", "DmaCopy"], ["DmaPlan", "BoardIo"]),
    "io.serial": ("Serial", "Tx", ["UartTx"], ["Fifo2"]),
    "soc.board": ("Assembly", "board", ["DmaSoc"], []),
}
OWNER = {module: key for key, (_, _, public, private) in PACKAGES.items() for module in public+private}
CALL = re.compile(r"(\binst\s+\w+\s*=\s*)(\w+)(?=[(\[])")


def rebuild(work):
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32", "-mno-relax",
        "-c", HERE/"dirty.S", "-o", "dirty.o")
    if "There are no relocations" not in run(work, "llvm-readelf", "-r", "dirty.o"):
        raise ValueError("unexpected firmware relocation")
    run(work, "llvm-objcopy", "-O", "binary", "-j", ".text", "dirty.o", "code.bin")
    if image_text((work/"code.bin").read_bytes().ljust(1024, b"\0")) != IMAGE.read_text():
        raise ValueError("assembly differs from dirty.hex")


@dataclass
class Build:
    work: Path
    args: list

    def xumi(self, compiler, *options):
        return run(self.work, compiler, *self.args, *options, timeout=180)


def flat(root, mode, dirty):
    work = root/mode
    args = generate.materialize(work, mode=mode, debug=True)
    if dirty:
        if digest(IMAGE) != SHA:
            raise ValueError("changed test ROM")
        (work/"code.hex").write_bytes(IMAGE.read_bytes())
        top = work/(TOP+".xdl")
        text = edit(top.read_text(), "    in gpio_i:", generate.ports(TAPS, " @sys") + ",\n    in gpio_i:")
        drives = []
        for pin in TAPS:
            signal = pin.replace("lower_", "local_") if mode == "off" else pin
            drives.append(f"        drive {pin} = machine.{signal}\n")
        top.write_text(edit(text, "        drive gpio_o =", "".join(drives)+"        drive gpio_o ="))
        (work/"project.json").unlink()  # The original manifest no longer describes the tapped test top.
    return Build(work, args)


def qualify(module, text):
    imports = {}

    def reference(match):
        name = match[2]
        key = OWNER[name]
        if OWNER.get(module) == key:
            return match[0]
        _, alias, public, _ = PACKAGES[key]
        if name not in public:
            raise ValueError(f"{module} crosses private boundary to {name}")
        imports[key] = alias
        return match[1]+alias+"."+name

    body = CALL.sub(reference, text)
    headers = [f"import {key}" + ("" if key.split(".")[-1] == alias else " as "+alias)
               for key, alias in sorted(imports.items())]
    return "\n".join([*headers, body])


def install(path, text):
    if path.exists():
        if path.read_text() != text:
            raise ValueError(f"different source for the same shared dependency: {path}")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def libraries(root, mode, original):
    """Point both CLI invocations at exactly the same sources except the board assembly."""
    args = [f"tops/{mode}/{TOP}.xum"]
    expected = {TOP}
    for key, (name, _, public, private) in PACKAGES.items():
        if key == "soc.mem.cache" and mode == "off":
            continue
        path = Path("boards", mode) if key == "soc.board" else Path("lib", *key.split("."))
        lines = [f"library {name} {{"]
        for access, members in [("export", public), ("private", private)]:
            for module in members:
                expected.add(module)
                text = (original.work/(module+".xdl")).read_text()
                install(root/path/(module+".xum"), qualify(module, text))
                lines.append(f'    {access} {module} from "{module}.xum"')
        install(root/path/"entry.xum", "\n".join(lines+["}", ""]))
        args.extend(["--library", f"{key}={path}/entry.xum"])
    if {f.stem for f in original.work.glob("*.xdl")} != expected:
        raise ValueError("unexpected flat project membership")
    install(root/args[0], qualify(TOP, (original.work/(TOP+".xdl")).read_text()))
    for key in ("CODE", "DATA"):
        name = key.lower()+".hex"
        install(root/name, (original.work/name).read_text())
        args.extend(["--image", key+"="+name])
    return Build(root, args)
