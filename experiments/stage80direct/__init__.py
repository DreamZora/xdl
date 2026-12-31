"""Build a separate ordinary XDL library root from the frozen file manifest."""
from hashlib import sha256
import json
from pathlib import Path

from experiments.legacy_release import ROOT as V1
from xumi_tools.coverage import require

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
ORIGINAL = V1 / "stdlib"
BASE = json.loads((HERE / "base.json").read_bytes())
REPLACEMENTS = {
    "XMux": "    drive valid = sel <= (N - 1)",
    "XOneHotDecode": "    drive valid = addr.padded < N",
}


def prepare(base, destination):
    """Build the current single-root trial, including both exporting catalogs."""
    return _prepare(base, destination, include_native=True)


def prepare_snapshot(base, destination):
    """Recreate the historical std-only fix for replay of the archived trials."""
    return _prepare(base, destination, include_native=False)


def _prepare(base, destination, *, include_native):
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
    catalogs = {"std/coding.xdl": "XIndexValid.xdl"}
    if include_native:
        catalogs["native/coding.xdl"] = "../std/XIndexValid.xdl"
    for key, source in catalogs.items():
        require(data[key].count(b"}") == 1, key)
        member = f'    private XIndexValid from "{source}"\n'.encode()
        data[key] = data[key].replace(b"}", member + b"}")
    data["std/XIndexValid.xdl"] = (HERE / "XIndexValid.xdl").read_bytes()
    destination.mkdir()
    for name, content in data.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(content)
    return {k: sha256(v).hexdigest() for k, v in data.items()}
