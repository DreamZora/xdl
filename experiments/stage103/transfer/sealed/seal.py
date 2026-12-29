"""Commit to exact file contents and both independently generated traces."""
import hashlib
import json
from pathlib import Path

from check import trace

here = Path(__file__).resolve().parent
seal = hashlib.sha256()


def add(name, data):
    seal.update(name.encode() + b"\0" + str(len(data)).encode() + b"\0" + data)


for p in sorted(here.rglob("*")):
    if p.is_file() and "__pycache__" not in p.parts:
        add(p.relative_to(here).as_posix(), p.read_bytes())
for updated in (False, True):
    data = "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
                   for row in trace(updated))
    add("after.jsonl" if updated else "before.jsonl", data.encode())
print(seal.hexdigest())
