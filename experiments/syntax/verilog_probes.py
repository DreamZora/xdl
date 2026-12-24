"""Targeted RTL dialect checks for width isolation and escaped hierarchy names."""

from itertools import product

from .check import simulate
from .frontend import compile_source
from .project import Project
from .verify_rtl import run, write_dut, yosys_read


SIZING = """module Sizing[W: pos = 8](
    in a: uint[W], in b: uint[W], in choose: bit,
    out wrap_sum: uint[W+1], out diff_sum: uint[W+1], out mixed: uint[W+1],
    out selected: uint[W+1], out flags: uint[2], out joined: uint[2*W+1]
) {
    let sum = a +& b
    drive wrap_sum = (a +% b) +& a
    drive diff_sum = (a -% b) +& b
    drive mixed = slice(sum, W - 1, 0) +& b
    drive selected = (choose ? (a +% b) : slice(sum, W, 1)) +& a
    drive flags = cat(bit_at(sum, W), bit_at(a +% b, 0))
    drive joined = cat(a +& b, a -% b)
}"""

KEYWORDS = {
    "leaf": """module always(in input: uint[8], out output: uint[8]) {
        let wire = input +% 1
        drive output = wire
    }""",
    "top": """module Wrapper(in arg: uint[8], out result: uint[8]) {
        inst case = always(input = arg -% 1)
        drive result = case.output
    }""",
}


def vectors(width):
    mask = (1 << width) - 1
    values = sorted({0, 1, mask >> 1, mask - 1, mask})
    for a, b, choose in product(values, values, (0, 1)):
        total = a + b
        low, diff = total & mask, (a - b) & mask
        yield (dict(a=a, b=b, choose=choose),
               dict(wrap_sum=low+a, diff_sum=diff+b, mixed=low+b,
                    selected=(low if choose else total >> 1) + a,
                    flags=((total >> width) << 1) | (total & 1),
                    joined=(total << width) | diff))


def verify(work, target):
    count = 0
    for width in (1, 2, 8, 33, 65):
        design = compile_source(SIZING, {"W": width})
        write_dut(work, design.rtl(target=target), target)
        samples = list(vectors(width))
        try:
            simulate(work, design, samples, target)
        except RuntimeError as exc:
            raise RuntimeError(f"Sizing W={width} target={target}: {exc}") from exc
        count += len(samples)
    build = Project().build(KEYWORDS, "Wrapper")
    write_dut(work, build.rtl(target=target), target)
    # Wrapper forwards arg through two inverse wrapping operations.
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; prep -top Wrapper -flatten; check -assert; "
        "sat -verify -prove result arg")
    print(f"{target}: {count} nested-width samples passed and escaped hierarchy proved")
