"""Build a separate ordinary XDL library root from the frozen file manifest."""
from hashlib import sha256
import json
from pathlib import Path

from xdl_tools.coverage import require

HERE = Path(__file__).resolve().parent
BASE = json.loads((HERE / "base.json").read_bytes())
REPLACEMENTS = {
    "XMux": "    drive valid = sel <= (N - 1)",
    "XOneHotDecode": "    drive valid = addr.padded < N",
}


def prepare(base, destination):
    """Read a complete, matching baseline before creating a fresh library root."""
    data = {}
    for name, expected in BASE.items():
        data[name] = (base / name).read_bytes()
        require(sha256(data[name]).hexdigest() == expected, f"wrong library input: {name}")

    for name, old in REPLACEMENTS.items():
        key = f"std/{name}.xdl"
        require(data[key].count(old.encode()) == 1, key)
        data[key] = data[key].replace(old.encode(), b"    drive valid = check.valid")
        data[key] = data[key].replace(b"    drive ",
                                      b"    inst check = XIndexValid[N = N](index = index)\n"
                                      b"    drive ", 1)
    key = "std/coding.xdl"
    require(data[key].count(b"}") == 1, key)
    data[key] = data[key].replace(b"}", b'    private XIndexValid from "XIndexValid.xdl"\n}')
    data["std/XIndexValid.xdl"] = (HERE / "XIndexValid.xdl").read_bytes()
    destination.mkdir()
    for name, content in data.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)
    return {k: sha256(v).hexdigest() for k, v in data.items()}
