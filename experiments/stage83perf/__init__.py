"""Paired cold delivery and strict map checks on two unchanged system projects."""
from pathlib import Path

from ..stage74.report import require
from ..stage79a import PHASES
from ..stage82delivery import read

HERE = Path(__file__).resolve().parent
BASE = "45262762076ed7edf83254c3781709d6ac3c068b7d2bd9ece5a2adf9944c607c"
REORDERED = {
    "r6c": "347835dcee78c20acd1e145708d9c5e117ebd47975a756e2c5096023049fe565",
    "n4b": "989c6ef214c62bed72362c975cc4351c9a1950e2419844acc70d1c4ba7a90f96",
}
EXTRA = ("reordered", "stale", "duplicate")
RSS_ORDERS = ["ABR", "BRA", "RAB"]


def reference():
    prev = read(HERE.parent / "stage79c/samples.json.gz")
    variants = {name: dict(reordered=REORDERED[name],
                           stale=prev["runs"][name]["stale"]["input"],
                           duplicate=prev["runs"][name]["duplicate"]["input"])
                for name in PHASES}
    return dict(cases=prev["cases"], variants=variants)


def variants(data):
    # Move the last root key first, preserving total byte count and all nested values.
    require(data.endswith(b"\n}\n") and data.count(b'"source_comments": true') == 1, "map format")
    pos = data.rindex(b',\n  "top":')
    yield "reordered", b'{\n\t' + data[pos+4:-3] + b',' + data[1:pos] + b'\n}\n '
    yield "stale", data.replace(b'"source_comments": true', b'"source_comments": false')
    yield "duplicate", data[:-2] + b',"format":"unknown"}\n'


def groups(name):
    *outputs, mapping = PHASES[name]
    return dict(delivery=(*outputs, mapping, "verify"), emit=(mapping,), verify=("verify",),
                **{mode: (mode,) for mode in EXTRA})
