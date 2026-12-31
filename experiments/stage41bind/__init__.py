"""The fixed-point MAC caller with a combinational or a registered multiplier."""
from pathlib import Path
from textwrap import indent
import re

from xumi_tools.project import digest
from ..baselines.fixed import SOURCES
from ..evidence import read_bytes, snapshot

HERE = Path(__file__).resolve().parent
REVISION = "bd5a2d6f21efbd49c2a754ed5959292ad11db18173d92f9991c1618c71a20003"
PIPE, MUL = map(Path, SOURCES)
STAGES = (3, 4)


def source_digests():
    with snapshot(REVISION, *SOURCES) as root:
        return {p.name: digest(root/p) for p in (PIPE, MUL)}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def multiplier(stages):
    require(stages in STAGES, stages)
    # Keep the signed partial products and adder tree from the reference design.
    body = read_bytes(REVISION, MUL).decode().split(") {\n", 1)[1]
    start, end = body.split("    drive product = ")
    require(end == "low_half +% high_half\n}\n", "check the original multiplier")
    register = '        reg saved: uint[16]\n' if stages == 4 else ''
    if stages == 4:
        output = """        let total = low_half +% high_half
        next saved = rst ? 0 : advance ? total : saved
        drive product = saved"""
    else:
        output = "        drive product = low_half +% high_half"
    return f"""module Mul8(
    in clk: clock, in rst: bit @pipe, in advance: bit @pipe,
    in a: uint[8] @pipe, in b: uint[8] @pipe, out product: uint[16] @pipe
) {{
    domain pipe = rising(clk) reset none
    sync pipe {{
{register}{indent(start, '    ')}
{output}
    }}
}}
"""


def caller(stages):
    """Preserve the existing ports and arithmetic. Bind only one pipeline depth per project."""
    require(stages in STAGES, stages)
    text = read_bytes(REVISION, PIPE).decode()
    inputs, body = text.split("    sync rising(clk) reset high(rst) {\n")
    inputs = inputs[inputs.index("module FixedPipe"):]
    inputs = inputs.replace("FixedPipe(", f"FixedPipe[STAGES: pos = {stages}](")
    inputs = re.sub(r": (bit|uint\[\d+\])", r": \1 @pipe", inputs)
    inputs = inputs.replace(") {", f") where STAGES == {stages} {{")
    body = re.sub(r"^(        reg .*) = 0$", r"\1", body, flags=re.M)
    advance = "move1"
    if stages == 4:
        advance = "move0"
        # The only new slot spans the two modules. It reserves the same transaction.
        body = body.replace("        let move3", """        reg full0: bit
        reg tag0: uint[16]
        reg add0: uint[16]
        let move3""")
        body = body.replace("        // Q1.7", "        let move0 = !full0 | move1\n\n        // Q1.7")
        body = body.replace("        next full1", """        next full0 = move0 ? valid_in : full0
        next tag0 = move0 ? seq_in : tag0
        next add0 = move0 ? addend : add0

        next full1""")
        body = body.replace("bit_at(addend, 15), addend", "bit_at(add0, 15), add0")
        body = body.replace("move1 ? valid_in", "move1 ? full0").replace("move1 ? seq_in", "move1 ? tag0")
        body = body.replace("drive ready_in = move1", "drive ready_in = move0")
    body = body.replace("Mul8(a = a", f"Mul8(clk = clk, rst = rst, advance = {advance}, a = a")
    body = re.sub(r"^(        next \w+ = )", r"\1rst ? 0 : ", body, flags=re.M)
    require(body.count("rst ? 0 :") == 3 * stages, "check the original caller")
    return inputs + "    domain pipe = rising(clk) reset none\n    sync pipe {\n" + body
