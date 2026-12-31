"""Video edge filter, sharing the original two-line window and elastic register."""
from types import SimpleNamespace

from ..example_history import ROOT

W, H = 7, 5
PORTS = (dict(rst=1, valid_in=1, pixel=8, ready_out=1),
         dict(ready_in=1, valid_out=1, strength=8, x=3, y=3, first=1, eol=1, last_out=1))
CASE = SimpleNamespace(top="VideoEdge", name="VideoEdge", ports=PORTS)
# The wiring contracts and fault reports address the original slices and source lines.
SOURCES = [ROOT / "examples" / path for path in ("video/VideoEdge.xdl", "window/Window.xdl", "elastic/next.xdl")]
