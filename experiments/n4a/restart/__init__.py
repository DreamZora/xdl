"""Build the N4a clearable variant from the frozen N3 synchronous hierarchy."""
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...conv import project
from ...conv.audit import digest
from ...conv.hardware.structure import GRAPH as ORIGINAL
from ...evidence import read_json
from ...tiny_tpu.sync import LICENSE

TOP = "ReConv"
EXAMPLE = project.SOURCE.parent / "n4a" / "restart" / "ReConv.xdl"
GRAPH = {TOP: ORIGINAL["Conv"], **{k: v for k, v in ORIGINAL.items() if k != "Conv"}}
INPUTS = dict(project.INPUTS, clear=1)
OUTPUTS = project.OUTPUTS.copy()
_COMB = {"Quant", "Mul8"}
_ARCHIVE = "da64e38bb54af7a634754419df658f192b3a48df7ba3441a87511cccc2672221"
_N3_SOURCES = "e73e919f60204f2759a3f2ff5882827edc29002b9be9661be1686642d8f07918"


def _adapt(name, text):
    if name in _COMB:
        return text
    if text.count("in rst: bit,") != 1 or text.count("sync rising(clk) reset high(rst)") != 1:
        raise ValueError(f"{name}: expected the N3 synchronous reset")
    text = text.replace("in rst: bit,", "in rst: bit, in clear: bit,")
    if name == "Conv":
        text = text.replace("module Conv(", "module ReConv(").replace(
            "per synchronous reset", "per synchronous reset or clear")
    # Keep the reset tree intact. Only clocked children need this data input.
    children = {inst: unit for inst, unit in ORIGINAL[name].items() if unit not in _COMB}
    for inst, unit in children.items():
        binding = f"inst {inst} = {unit}(clk = clk, rst = rst,"
        if text.count(binding) != 1:
            raise ValueError(f"{name}.{inst}: expected a direct clock and reset")
        text = text.replace(binding, binding + " clear = clear,")
    if text.count("rst = rst,") != len(children):
        raise ValueError(f"{name}: unexpected reset connection")

    regs = re.findall(r"^        reg (\w+): [^=\n]+ = (\w+)$", text, re.M)
    initial = dict(regs)

    def update(match):
        key = match[1]
        if key not in initial:
            raise ValueError(f"{name}: no unique initial value for {key}")
        return match[0] + f"clear ? {initial.pop(key)} : "

    text = re.sub(r"^        next (\w+) = ", update, text, flags=re.M)
    if initial or len(regs) != text.count("        reg "):
        raise ValueError(f"{name}: incomplete register coverage")
    text, count = re.subn(r"^(        write \w+\(fill, [ab], )(w[0-3]\))$", r"\g<1>!clear & \g<2>",
                          text, flags=re.M)
    if count != (8 if name == "TileQueue" else 0) or count != text.count("        write "):
        raise ValueError(f"{name}: incomplete RAM enable coverage")
    return text


def _sources():
    manifest = read_json(_ARCHIVE, "experiments/conv/results.json")
    if digest(manifest["sources"]) != _N3_SOURCES:
        raise ValueError("N3 source inventory changed")
    with TemporaryDirectory() as tmp:
        originals = project.stage_sources(Path(tmp))
        if {p.name: sha256(p.read_bytes()).hexdigest() for p in originals} != manifest["sources"]:
            raise ValueError("unreviewed N3 source change")
        return {("ReConv.xdl" if p.stem == "Conv" else p.name):
                _adapt(p.stem, p.read_text()).encode() for p in originals}


def stage_sources(work: Path) -> list[Path]:
    """Return ReConv first, then its libraries. Keep the upstream license beside them."""
    sources = _sources()
    if sources[EXAMPLE.name] != EXAMPLE.read_bytes():
        raise ValueError("ReConv.xdl differs from the reviewed adaptation")
    work.mkdir(parents=True, exist_ok=True)
    files = sources | {LICENSE.name: LICENSE.read_bytes()}
    for name, data in files.items():
        path = work / name
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"refusing to replace different source {path}")
    for name, data in files.items():
        path = work / name
        if not path.exists():
            path.write_bytes(data)
    return [work / name for name in sources]


def command(work, binary):
    top, *libs = stage_sources(work)
    return [binary, top.name, *(item for p in libs for item in ("--lib", p.name))]
