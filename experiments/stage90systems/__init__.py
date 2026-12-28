"""Replay system-scale in-memory edits through the real stdio server."""

import json
from pathlib import Path

from ..stage86edits import Design


class Fixture:
    def __init__(self, key):
        d = Design(key)
        self.inputs = (d.top, "Imm32.xdl", "code.hex")
        self.core = d.core
        self.line = d.line
        self.top = d.name
        self.files = d.files.copy()
        self.files["xdl.toml"] = (
            f'version = 1\ntop = "{d.name}"\nsource = "{d.top}"\n'
            f'libs = {json.dumps(d.req["libs"])}\n'
            '[images]\nCODE = "code.hex"\nDATA = "data.hex"\n').encode()
        self.bad = {"Imm32.xdl": d.edits["error"][1],
                    "code.hex": b'zz\n' + d.files["code.hex"].split(b'\n', 1)[1]}

    def write(self, root):
        for name, data in self.files.items():
            (root / name).write_bytes(data)
        return root / "xdl.toml"
