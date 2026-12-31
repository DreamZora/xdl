"""Keep CLI paths stable and independent of the temporary working directory."""
from pathlib import Path

from ..example_history import ROOT
from ..tiny_tpu.sync import materialize as array

SOURCE = ROOT / "examples" / "conv"
LOCAL = ("Conv", "TileQueue", "Accumulate", "Writeback", "Quant")
INPUTS = dict(rst=1, valid_in=1, a_in=32, b_in=32, ready_out=1)
OUTPUTS = dict(ready_in=1, valid_out=1, out_addr=8, out_sum=32, out_value=8,
               last=1, finished=1, wr_mask=4, rd_mask=4, wr_slot=1, rd_slot=1,
               used=2, launch=1, raw_done=1, commit=1, publish=1, tag=7,
               a_tile=128, b_tile=128, partial=512)


def stage_sources(work: Path) -> list[Path]:
    files = array(work)
    local = []
    for name in LOCAL:
        path = work / f"{name}.xdl"
        data = (SOURCE / path.name).read_bytes()
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"refusing to overwrite {path}")
        path.write_bytes(data)
        local.append(path)
    return local + files


def materialize(work: Path, compiler: Path) -> list[str]:
    top, *libraries = stage_sources(work)
    cmd = [str(compiler.resolve(strict=True)), top.name]
    for file in libraries:
        cmd.extend(["--lib", file.name])
    return cmd
