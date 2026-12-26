"""Stage the seven original sources, using stable relative paths in diagnostics."""
from shutil import copyfile

from ...syntax.verify_rtl import ROOT

EXAMPLES = ROOT / "examples" / "tiny_tpu"
LIBS = ("Input4", "Controller4", "Array4", "Result4", "Pe", "Mul8")


def project(work, binary):
    command = [binary, "TinyTpu.xdl"]
    for name in ("TinyTpu", *LIBS):
        folder = EXAMPLES if name != "Mul8" else EXAMPLES.parent / "mac"
        filename = f"{name}.xdl"
        copyfile(folder / filename, work / filename)
        if name != "TinyTpu":
            command.extend(("--lib", filename))
    return command
