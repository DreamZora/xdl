"""Compare fresh hardware reports with fixed archives and the two requested builds."""
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
FIELDS = {"35a": "tools.xdl", "35b": "tools.xdl.sha256", "36a": "tools.sha256.compiler",
          "36b": "tools.xdl", "36c": "inputs.xdl", "36d": "compilers.baseline"}


def check(stage, data, baseline, candidate):
    """Permit differences only in compiler hashes, after checking them against the binaries."""
    if baseline == candidate:
        raise ValueError("expected distinct builds")
    name = "report.json" if stage.startswith("35") else "results.json"
    archive = (HERE.parent/("stage"+stage)/name).read_bytes()
    expected, actual = json.loads(archive), json.loads(data)

    def bind(field, digest):
        node, original = actual, expected
        *path, key = field.split(".")
        for item in path:
            node, original = node[item], original[item]
        if node[key] != digest:
            raise ValueError(f"{stage} wrong build at {field}")
        original[key] = digest

    bind(FIELDS[stage], baseline)
    if stage == "36d":
        bind("compilers.candidate", candidate)
    if actual != expected:
        raise ValueError(f"{stage} different inputs, tools or results")
    return dict(archive=sha256(archive).hexdigest(), measured=sha256(data).hexdigest())
