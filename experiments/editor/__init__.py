"""Exercise public editor entry points from the repository root."""

import os
from pathlib import Path
import sys

COMPILER = Path(os.environ.get("XDL_EDITOR_COMPILER", "target/release/xdl")).resolve()
EDITOR = [sys.executable, "-m", "xdl_tools.editor"]
