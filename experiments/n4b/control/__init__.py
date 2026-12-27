"""N4b register interface and one 1024-word shared memory with R6c handshakes."""
from pathlib import Path

from ...interconnect.generate import FORWARD, REVERSE
from ...r6c.shared import BASE, INPUTS as RAM_INPUTS, OUTPUTS as RAM_OUTPUTS
from ...syntax.verify_rtl import ROOT

SIZE = 4096
SOURCES = ("ConvControl.xdl", "SharedRam.xdl")
RAM_INPUTS = RAM_INPUTS | dict(scan_addr=10)
INPUTS = dict(rst=1, **FORWARD, busy=1, done=1, error=1)
OUTPUTS = dict(**REVERSE, start=1, ack=1, base=32)


def stage_sources(work: Path) -> list[Path]:
    work.mkdir(exist_ok=True, parents=True)
    result = []
    for name in SOURCES:
        path = work/name
        data = (ROOT/"examples/n4b"/name).read_bytes()
        if path.exists() and path.read_bytes() != data:
            raise ValueError(f"refusing to replace different source {path}")
        path.write_bytes(data)
        result.append(path)
    return result
