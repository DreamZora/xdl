"""Single-ID burst manager for the original N4a convolution engine."""
from pathlib import Path

from ...n4a import engine
from ...r6c import MASTER, SLAVE, STATUS

TOP = "ConvDma"
SOURCE = engine.SOURCE.parents[1] / "n4b" / "ConvDma.xdl"
PLAN = engine.SOURCE.parents[1] / "dma" / "DmaPlan.xdl"
GRAPH = {TOP: dict(engine="ConvEngine", plan="DmaPlan"), "DmaPlan": {}, **engine.GRAPH}
DEBUG = dict(beat_valid=1, beat_ready=1, a_word=32, b_word=32, store=1,
             store_index=8, store_sum=32, store_value=8, clear=1)
INPUTS = dict(rst=1, start=1, ack=1, base=32) | SLAVE
OUTPUTS = STATUS | MASTER | DEBUG


def stage_sources(work: Path) -> list[Path]:
    files = engine.stage_sources(work)
    for source in (SOURCE, PLAN):
        target = work / source.name
        data = source.read_bytes()
        if target.exists() and target.read_bytes() != data:
            raise ValueError(f"refusing to replace different source {target}")
        target.write_bytes(data)
    return [work / SOURCE.name, work / PLAN.name, *files]
