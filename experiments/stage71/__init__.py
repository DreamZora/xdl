"""71b. Require real candidate programs for all compiler and simulator observations."""

from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FORMATS = ("sv", "v", "rtlil", "gates")
FEEDBACK = {
    "compat": ["F21"],
    "edits": ["F01", "F03", "F08", "F09", "F12", "F15", "F35", "F36"],
    "public": ["F01", "F03", "F08", "F09", "F12", "F35", "F36"],
    "arithmetic": ["F15", "F33", "F34"],
    "ranges": ["F16"],
    "widths": ["F15"],
    "names": ["F21"],
    "source_map": ["F21"],
    "memory": ["F03", "F12"],
    "multiclock": ["F01"],
    "errors": ["F31", "F39"],
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def current(stage):
    """Reference for a development run; never used to verify an older publication."""
    if stage == "stage42four":
        return json.loads((HERE / "evidence/v0.1.0a1/four.json").read_bytes())
    return json.loads((HERE.parent/stage/"results.json").read_bytes())


def fingerprint(record):
    return sha256(json.dumps(record, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
