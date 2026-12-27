"""Identify file-backed VPI plugins in Icarus text programs."""
import os
from pathlib import Path
import re


def plugins(program):
    # For a named module without an absolute path, the VVP search path decides
    # the actual file. Do not assume the caller's cwd is that file's origin.
    paths = []
    with Path(program).open("rb") as source:
        for line in source:
            if not line.startswith((b"#!", b":")):
                break
            match = re.fullmatch(rb':vpi_module "([^"]+)";', line.strip())
            if match:
                path = Path(os.fsdecode(match[1]))
                if path.is_absolute():
                    paths.append(path)
    return paths
