"""Isolated digital-library probes. No toolchain download on import or replay."""

from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = json.loads((HERE / "models.json").read_bytes())


def verified(data, expected, name):
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"unrecognized input: {name}")
    return data
