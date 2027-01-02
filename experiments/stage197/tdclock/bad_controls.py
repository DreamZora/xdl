"""Inject duplicate and opposed writes into a single FF position."""
from pathlib import Path
import re

text = Path("/model/device.toml").read_text()
line, = [s for s in text.splitlines() if s.startswith('{name="x15y8z1q0_raw"')]
first, *other = re.findall(r"\{bit=\d+,value=(?:true|false)\}", line)
assert len(other) == 3
opposite = first.replace("true", "false") if "true" in first else first.replace("false", "true")
for name, fault in (("duplicate", first+","+first), ("shared", opposite)):
    with Path("/mutants", name+".toml").open("x") as stream:
        stream.write(text.replace(line, line.replace(first, fault)))
