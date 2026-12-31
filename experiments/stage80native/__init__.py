"""Audit the direct implementation through its second public catalog."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage78lang.replay import digest, fingerprint, require
from ..stage80direct import ORIGINAL, prepare
from ..stage80direct.run import audit as audit_direct, read
from ..stage80select import HERE as SELECT
from ..stage80select.faults import SOURCES
from ..stage80select.parameterized import ALL

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
CODING = "native.coding"
REFERENCE = HERE.parent / "stage80direct/results.json.gz"


def wrapper(path):
    text = path.read_bytes()
    require(text.count(b"import std.coding as C") == 1, path)
    return sha256(text.replace(b"import std.coding as C", b"import native.coding as C")).hexdigest()


def audit(report):
    direct = read(REFERENCE)
    audit_direct(direct)
    require(report["reference"] == digest(REFERENCE), "different direct reference")
    for key in ("identity", "tools", "faults", "private"):
        require(report[key] == direct[key], key)
    require(report["errors"] == {k: v.replace("std$coding$$", "native$coding$$")
                                 for k, v in direct["errors"].items()}, "errors")
    with TemporaryDirectory() as tmp:
        expected = prepare(ORIGINAL, Path(tmp) / "stdlib")
    require(report["sources"] == expected, "wrong library")
    require(expected.keys() == direct["sources"].keys() and
            {k for k, v in expected.items() if v != direct["sources"][k]} == {"native/coding.xdl"},
            "unexpected library changes")
    require(report["cases"].keys() == {case.key for case in ALL}, "missing case")
    known = orc = invalid = hardware = rows = unknown = 0
    for case in ALL:
        result = report["cases"][case.key]
        previous = direct["cases"][case.key]
        source = SOURCES[case.name]
        expected = dict(previous, source=wrapper(source))
        if case.w != 65:
            expected["events"] = dict(previous["events"], source=wrapper(SELECT / ("Cold" + source.name)))
        require(fingerprint(result) == fingerprint(expected), (case.key, "direct comparison"))
        known += result["known"]
        invalid += result["invalid"]
        if result["orc"] == "checked":
            orc += result["known"]
        if case.w != 65:
            hardware += len(result["hardware"])
            rows += result["rows"]
            unknown += result["rows"] - result["known"]
    return dict(cases=len(ALL), known=known, invalid=invalid, orc_known=orc,
                hardware=hardware, rows=rows, unknown=unknown)
