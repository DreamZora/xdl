"""Exercise public editor entry points from the repository root."""

import os
from pathlib import Path
import sys

COMPILER = Path(os.environ.get("XUMI_EDITOR_COMPILER", "target/release/xumi")).resolve()
EDITOR = [sys.executable, "-m", "xumi_tools.editor"]
