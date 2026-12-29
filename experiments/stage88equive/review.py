"""Recompute all map mutations, physical-file locations and historical record bindings."""
import argparse
from hashlib import sha256
from json import loads
from pathlib import Path

from ..stage7d.measure import digest
from ..stage74.report import require
from ..stage88equiv.review import read
from ..stage88equivd.review import RESULT as HARDWARE, review as replay
from ..stage88verify import HERE as VERIFY, PROGRAMS
from ..stage88verify.review import validate
from . import HERE
from .matrix import inputs, matrix

RESULT = HERE / "results.json.gz"
BOUNDARY = {
    "lib.rs": "a4e1fc04264647f892639d963d37dd36112be582200caf5ba1656fc872efff99",
    "main.rs": "90c939c1f1b8930eebcfb158de65c47b1c6be91fe5cd4369423669aad5547951",
    "rtl/mapping.rs": "3593070f3f51fe16923c971491734063242564fd00c4ababb55450de9f02cdeb",
    "rtlil.rs": "0021e3ab62c4b5f2a54efac273d0183a7c6c4c22ceaa1983ea48d492855be5a1",
}


def verify_matrix(rows):
    require(set(rows) == {"X", "Top"}, "wrong matrix selection")
    total = 0
    for name, group in rows.items():
        files = group["files"]
        _, sources = inputs(name)
        tree = loads(files["netmap"])
        require(tree["sources"] == {k: sha256(s.encode()).hexdigest()
                                    for k, s in sources.items() if k.endswith(".xdl")}, name)
        archived = group["rows"]

        def recorded(label, phase, *_):
            require(label in archived, f"no response for {label}")
            replies = archived[label]["replies"]
            require(len(replies) == 3, label)
            return replies[{"before": 0, "edit": 1, "restored": 2}[phase]]

        actual = matrix(name, files, recorded)
        require(actual == archived, "wrong edit, command order or response count")
        total += len(actual)
    require(total == 167, "matrix coverage")


def review(data):
    controls = read(VERIFY / "results/controls.json.gz")
    validate(controls)
    require(data["programs"] == PROGRAMS == controls["build"]["programs"], "wrong build")
    require(data["boundary"] == BOUNDARY, "changed source boundary")
    require(data["hardware"] == dict(archive=digest(HARDWARE), new_replays=0), "replay attribution")
    old = read(HARDWARE)
    replay(old)
    require(old["programs"]["B"] == PROGRAMS["A"], "incorrect baseline")
    for key in ("mapping", "exports", "edges"):
        require(data[key] == old[key], key)
    verify_matrix(data["matrix"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?", default=RESULT)
    review(read(parser.parse_args().archive))
    print("88e: 24 pairs, 167 cases x 3 checks x 2 programs, 24 historical replays, 0 new")
