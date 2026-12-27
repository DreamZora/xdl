"""Generate a project and its independently predicted trace from one arithmetic pipeline choice."""
import json

from . import caller, multiplier
from .traffic import reference

TOP = """version = 1
top = "FixedPipe"
source = "FixedPipe.xdl"

[params]
STAGES = {stages}

[dependencies]
mul = {{ path = "mul/xdl.toml", version = "1.0.0" }}

[tests]
transactions = "events.jsonl"
"""
CHILD = """version = 1
top = "Mul8"
source = "Mul8.xdl"

[package]
name = "mul"
version = "1.0.0"
"""


def generate(directory, stages):
    events, _, _ = reference(stages)
    directory.mkdir(parents=True, exist_ok=False)
    child = directory/"mul"
    child.mkdir()
    (child/"Mul8.xdl").write_text(multiplier(stages))
    (child/"xdl.toml").write_text(CHILD)
    (directory/"FixedPipe.xdl").write_text(caller(stages))
    manifest = directory/"xdl.toml"
    manifest.write_text(TOP.format(stages=stages))
    with (directory/"events.jsonl").open("w") as f:
        for row in events:
            print(json.dumps(row, separators=(",", ":")), file=f)
    return manifest
