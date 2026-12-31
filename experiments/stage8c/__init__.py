"""Dual-clock input calendars, reference queues and edge-by-edge checks."""
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
TRAFFIC = ((2, 5, 0), (5, 2, 1), (5, 7, 0), (4, 6, 1))
FORMATS = ("sv", "v", "rtlil", "gates")


@dataclass(frozen=True)
class Design:
    top: str
    width: int = 8
    depth: int = 0

    @property
    def name(self):
        return self.top if self.top != "AsyncFifo" else f"fifo_{self.width}x{self.depth}"

    @property
    def params(self):
        return {"W": self.width, "D": self.depth} if self.top == "AsyncFifo" else {}

    @property
    def inputs(self):
        ports = dict(clk_src=1, clk_dst=1, rst_n=1, valid_in=1)
        if self.top in ("AsyncFifo", "Twins"):
            ports["data_in"] = self.width
        return ports | dict(ready_out=1)

    @property
    def outputs(self):
        ports = {} if self.top == "Twins" else dict(ready_in=1, valid_out=1)
        if self.depth > 1:
            ports["data_out"] = self.width
        if self.top in ("Twins", "Relay"):
            ports.update(offered=8, prior=8, recent=8, total=8, previous=8)
        return ports

    @property
    def sources(self):
        leaf = EXAMPLES / "storage"
        folder = EXAMPLES / "stage8c"
        if self.top == "EventBridge":
            return [leaf / "event.xum"]
        if self.top == "AsyncFifo":
            return [leaf / "async_fifo.xum"]
        files = [folder / f"{name}.xum" for name in (self.top, "Producer", "Consumer")]
        if self.top == "Relay":
            files.append(leaf / "async_fifo.xum")
        return files

    @property
    def graph(self):
        if self.top in ("EventBridge", "AsyncFifo"):
            return {self.top: {}}
        graph = {self.top: dict(source="Producer", sink="Consumer"), "Producer": {}, "Consumer": {}}
        if self.top == "Relay":
            fifo = "AsyncFifo$W$8$D$4"
            graph[self.top]["queue"] = fifo
            graph[fifo] = {}
        return graph


def designs():
    yield Design("Twins")
    yield Design("EventBridge", 1, 1)
    for depth in (2, 4, 8):
        for width in (1, 8, 17):
            yield Design("AsyncFifo", width, depth)
    yield Design("Relay", 8, 4)
