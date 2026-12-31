"""File-based 9b primitive adapter. The compiler remains target independent."""
from hashlib import sha256
from pathlib import Path
import re

from ..example_history import ROOT

EXAMPLES = ROOT / "examples/stage9b"
HERE = Path(__file__).resolve().parent


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, code, detail):
    if not condition:
        raise ValueError(f"{code}: {detail}")


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value),
            "E_NAME", value)
    return value


def model(target, candidate, external=None):
    key = candidate.get("model")
    file = external if key == "external" else target.primitive.files.get(key)
    require(file and file.is_file(), "E_MODEL", f"{target.primitive.name}.{key}")
    if key == "external":
        require(hash_file(file) == candidate.get("model_sha256"), "E_STALE_MODEL", file.name)
    return file
