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

    def changes(self, root, rounds):
        from ..editor.test_server import span
        from ..stage90reuse import STEPS

        versions = {}
        for name in self.inputs:
            uri = (root / name).as_uri()
            versions[uri] = 1
            yield "open", uri, self.files[name], [(u, v, []) for u, v in sorted(versions.items())]

        for step in STEPS * rounds:
            image = step.startswith("image")
            name = self.inputs[2 if image else 1]
            uri = (root / name).as_uri()
            versions[uri] += 1
            errors = []
            content = self.files[name]
            if step.endswith("error"):
                content = self.bad[name]
                if image:
                    code, path = "E_IMAGE", f"{self.top}.boot"
                    message = "image CODE: expected one hexadecimal word in BootRom"
                    source = root / "BootRom.xdl"
                    primary, related = span(0, 0, 2), span(17, 43, 47)
                    caller = f"{root / self.inputs[0]}:{198 if self.top == 'DmaSoc' else 229}:14"
                else:
                    code, path = "E_NAME", f"{self.top}.cpu.imm"
                    message = "unknown or unreadable value invalid in Imm32"
                    source = root / (self.core + ".xdl")
                    primary, related = span(18, 34, 41), span(self.line - 1, 13, 16)
                    caller = f"{source}:{self.line}:14"
                location = dict(uri=source.as_uri(), range=related)
                errors = [dict(source="xdl", severity=1, range=primary, code=code,
                               data=dict(instance=path, params={}),
                               message=f"{message} {{}} in instance {path} called from {caller}",
                               relatedInformation=[dict(location=location, message="Related source")])]
            yield step, uri, content, [(u, v, errors if u == uri else [])
                                       for u, v in sorted(versions.items())]
