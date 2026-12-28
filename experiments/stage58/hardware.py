"""Use the same explicit pin changes on the logical, bound and synthesized designs."""
from shutil import copyfile

from ..stage54bind import require, run
from ..stage55eda.hardware import parse
from . import HERE
from .structure import inspect


def replay(top, folder, rtl, expected, *models):
    flags = ["-DTAGGED"] if top == "Tagged" else []
    run("iverilog", "-g2012", *flags, "-s", "Probe", "-o", "probe", rtl, *models, HERE / "probe.sv",
        cwd=folder)
    lines = run("vvp", "probe", cwd=folder).splitlines()
    require(len(lines) == len(expected), (rtl, len(lines), len(expected)))
    for i, (line, value) in enumerate(zip(lines, expected, strict=True), 1):
        at, word = line.split()
        bits = "xx" if value is None else f"{value:02b}"
        require(int(at) == i and word == bits, (rtl, i, line, bits))


def check(top, path, vectors, expected, model=None, fault=""):
    folder = path.parent
    parse(folder, path, top)
    dialect = "-sv " if path.suffix == ".sv" else ""
    reads = [f"read_verilog {dialect}{path.name}"]
    if model:
        copyfile(model, folder / "cell.v")
        reads.append("read_verilog cell.v")
    words = []
    for row in vectors:
        word = row["d"] | (row.get("tag", 0) << 1)
        words.append(f'{row["clk"]}{row["rst"]}{row.get("ce", 1)}{word:02b}\n')
    (folder / "inputs.bin").write_text("".join(words))
    replay(top, folder, path, expected, *(["cell.v"] if model else []))
    run("yosys", "-q", "-p", "; ".join([*reads, "synth -top " + top, "check -assert",
                                        "write_json mapped.json", "write_verilog -noattr mapped.v"]),
        cwd=folder)
    replay(top, folder, "mapped.v", expected)
    if model:
        try:
            result = inspect(folder / "mapped.json", top)
        except ValueError as exc:
            require(fault and str(exc).startswith("unexpected pipeline wiring:"), str(exc))
            return dict(rejected=True)
        require(not fault, f"missed wiring fault {fault}")
        return result
