"""Original inputs and path-bearing diagnostics for the 1.0.1 composition audit."""
import atexit
from contextlib import ExitStack
from pathlib import Path

from ...evidence import snapshot
from . import cases

REVISION = "ab04cc401fd463b303ddcfb7a1e643d8fe7e1befc5a5913b8737063e0998cca6"
_path = Path("experiments/stage91/composition/fixture")
_files = ExitStack()
atexit.register(_files.close)
FIXTURE = _files.enter_context(snapshot(REVISION, _path)) / _path
TOP = "Top.xdl"
STAGE = "blocks/demo/Stage.xdl"
REG = "storage/parts/Register.xdl"
ENTRY = "storage/parts/regbank.xdl"
MUTATIONS, REJECTIONS = cases(TOP, STAGE, REG, ENTRY, "Stub.xdl")
