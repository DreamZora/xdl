"""Turn the R8 inputs into two firmware images and four user libraries."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...r6c import MASTER, SLAVE
from ...r8 import firmware, generate
from ...rv32.__main__ import run
from ...stage5.runner import edit
from ...stage8b.system import image_text

HERE = Path(__file__).resolve().parent
GROUPS = {
    "processor": ("PipeCore32", "Decode32", "Imm32", "Alu32", "Lane32", "IrqCsr", "RegFile"),
    "fabric": ("DmaSoc", "AxiBridge", "BootRom", "SharedRam", "WordCache", "CacheLine",
               "DmaControl", "DmaCopy", "DmaPlan"),
    "devices": ("BoardIo",),
    "link": ("UartTx", "Fifo2"),
}
ROOTS = ["station.xum"] + [arg for lib in GROUPS for arg in ("--library-root", f"packages/{lib}")]
ARGS = ROOTS + ["--image", "CODE=code.hex", "--image", "DATA=data.hex"]
OWNER = {name: lib for lib, members in GROUPS.items() for name in members}
DMA = {"d_" + name: width for name, width in (MASTER | SLAVE).items()}


def program(work, name, source, linker):
    (work/f"{name}.S").write_text(source)
    run(work, "clang", "--target=riscv32-unknown-elf", "-march=rv32i_zicsr", "-mabi=ilp32",
        "-mno-relax", "-DRACE=0", "-DRETRY=0", "-c", f"{name}.S", "-o", f"{name}.o")
    run(work, "ld.lld-21", "-m", "elf32lriscv", "--no-relax", *linker,
        f"{name}.o", "-o", f"{name}.elf")
    run(work, "llvm-objcopy", "-O", "binary", f"{name}.elf", f"{name}.bin")
    return (work/f"{name}.bin").read_bytes()


def build(work):
    code = (firmware.base.HERE/"copy.S").read_text()
    code = edit(code, "    lui     s1, 0x80004", "    jal     zero, .Lboot\n.Lcontinue:")
    code = edit(code, "    jal     zero, stop", "    jal     zero, .Lreport")
    io = edit((firmware.HERE/"io.S").read_text(), "    put     0x52\n    put     0x38\n    put     0x0a",
              (HERE/"report.S").read_text())
    rom = program(work, "boot", code + "\n" + io, ["-T", firmware.base.HERE/"link.ld"])
    if len(rom) != firmware.STOP - firmware.BASE + 4:
        raise ValueError("changed station ROM extent")
    node = program(work, "node", (HERE/"node.S").read_text(), ["--image-base=0", "-Ttext=0", "--entry=_start"])
    if not node or len(node) > 256:
        raise ValueError("monitor ROM exceeds 64 words")
    (work/"node.hex").write_text(image_text(node.ljust(256, b"\0")))
    return rom.ljust(firmware.SIZE, b"\0")


def snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def rewrite(name, text):
    package = OWNER.get(name)
    imports = set()

    def member(match):
        target = match[2]
        owner = OWNER[target]
        if package == owner:
            return match[1] + snake(target)
        imports.add(owner)
        return match[1] + owner + "." + snake(target)

    text = re.sub(r"(\binst\s+\w+\s*=\s*)(\w+)", member, text)
    text = edit(text, "module " + name, "module " + (snake(name) if package else "station"))
    return "".join(f"import soc.{lib}\n" for lib in sorted(imports)) + text


def materialize(work, mode, rom, *, debug):
    work.mkdir(parents=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        generate.materialize(root, mode=mode, div=24, debug=debug)
        members = {f.stem: f.read_text() for f in root.glob("*.xum")}
        (work/"data.hex").write_bytes((root/"data.hex").read_bytes())
    (work/"code.hex").write_text(image_text(rom))
    top = members.pop(generate.TOP)
    if debug:
        top = edit(top, "    in gpio_i:", generate.ports(DMA, " @sys") + ",\n    in gpio_i:")
        drives = "".join(f"        drive {k} = machine.{k}\n" for k in DMA)
        top = edit(top, "        drive gpio_o =", drives + "        drive gpio_o =")
    (work/"station.xum").write_text(rewrite(generate.TOP, top))
    for lib, names in GROUPS.items():
        libs = work/"packages"/lib/"soc"
        (libs/lib).mkdir(parents=True)
        index = [f"library {lib} {{"]
        for original in names:
            source = members.pop(original, None)
            if source is None and mode == "off" and original in ("WordCache", "CacheLine"):
                continue
            name = snake(original)
            file = f"{lib}/{name}.xum"
            (libs/file).write_text(rewrite(original, source))
            visibility = "export" if original == names[0] else "private"
            index.append(f'    {visibility} {name} from "{file}"')
        (libs/f"{lib}.xum").write_text("\n".join(index) + "\n}\n")
    if members:
        raise ValueError(f"unassigned modules {list(members)}")
