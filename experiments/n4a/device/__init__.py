"""Assemble the accelerator peripheral with the same convolution engine as N4a.2."""
from pathlib import Path

from ...interconnect.generate import FORWARD, REVERSE
from ...syntax.verify_rtl import ROOT
from ..engine import GRAPH as ENGINE_GRAPH

BASE = 0x40000000
TOP = "ConvDevice"
GRAPH = {TOP: {"engine": "ConvEngine"}, **ENGINE_GRAPH}
SOURCE = ROOT / "examples/n4a/ConvDevice.xdl"
INPUTS = dict(rst=1, **FORWARD)
DEBUG = dict(beat_valid=1, beat_ready=1, a_word=32, b_word=32,
             store=1, store_index=8, store_sum=32, store_value=8)
OUTPUTS = REVERSE | DEBUG
FINISH = 2162  # One sampling edge after the last write into result RAM.


def stage_sources(work: Path) -> list[Path]:
    from ..engine import stage_sources as stage_engine
    work.mkdir(exist_ok=True, parents=True)
    top = work/SOURCE.name
    data = SOURCE.read_bytes()
    if top.exists() and top.read_bytes() != data:
        raise ValueError(f"refusing to replace different source {top}")
    sources = [top, *stage_engine(work)]
    top.write_bytes(data)
    if (sources[1].name != "ConvEngine.xdl"
            or len({p.name for p in sources}) != len(sources)
            or any(not p.is_file() for p in sources)):
        raise ValueError("incomplete or conflicting ConvDevice hierarchy")
    return sources
