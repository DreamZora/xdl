"""Raw NHWC and OHWI storage, feeder and writeback around the restartable array."""
from pathlib import Path

from .. import restart

SOURCE = restart.EXAMPLE.parents[1] / "ConvEngine.xdl"
INPUTS = dict(rst=1, clear=1, load=1, offset=12, data_in=32, index=8)
OUTPUTS = dict(sum=32, value=8, finished=1, beat_valid=1, beat_ready=1, a_word=32, b_word=32,
               store=1, store_index=8, store_sum=32, store_value=8)
GRAPH = {"ConvEngine": {"layer": "ReConv"}, **restart.GRAPH}


def stage_sources(work: Path) -> list[Path]:
    target = work / SOURCE.name
    data = SOURCE.read_bytes()
    if target.exists() and target.read_bytes() != data:
        raise ValueError(f"refusing to replace different source {target}")
    files = restart.stage_sources(work)
    target.write_bytes(data)
    return [target, *files]
