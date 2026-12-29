"""Check the original material without executing either respondent's scripts."""
import gzip
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
LIBRARY = HERE.parent / "candidate"
ROLES = ("manual", "usinglib")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def equal(actual, expected):
    if actual != expected:
        raise ValueError(f"{str(actual)[:400]} != {str(expected)[:400]}")


def material(role, name):
    file = HERE / "responses" / role / name
    return file.read_bytes() if file.exists() else gzip.decompress(file.with_suffix(file.suffix+".gz").read_bytes())


def verify():
    record = json.loads((HERE / "record.json").read_text())
    for root, key in [(HERE, "frozen"), (LIBRARY, "library")]:
        for name, expected in record[key].items():
            equal(digest((root / name).read_bytes()), expected)
    equal(sorted(record["answers"]), list(ROLES))
    summary = {}
    for role in ROLES:
        for name, expected in record["answers"][role].items():
            equal(digest(material(role, name)), expected)
        first, second, final = [material(role, stage+".xdl")
                                for stage in ("first", "second", "final")]
        prefix = (HERE / "PatchPipe.xdl.in").read_bytes().split(b"{")[0]
        equal(first[first.index(b"module "):].split(b"{")[0], prefix)
        renamed, changes = re.subn(rb"\baccept\b", b"accept_data", first)
        equal(changes, 3 if role == "manual" else 2)
        equal(renamed, second)
        equal(second, final)
        equal(material(role, "second.log").replace(b"/second.xdl", b"/final.xdl"),
              material(role, "final.log"))
        start, end = [int(material(role, k)) for k in ("start", "end")]
        equal(0 < end-start <= 600, True)
        own = "probe" if role == "manual" else "check"
        log = [json.loads(s) for s in material(role, own+".log").splitlines() if s.startswith(b"{")]
        inputs = material(role, own+".jsonl").splitlines()
        equal(log.pop(), dict(checked=len(inputs), engine="interpreter", samples=len(inputs), status="ok"))
        for i, (row, tick) in enumerate(zip(inputs, log, strict=True), 1):
            equal((tick["sample"], tick["after"]), (i, json.loads(row)["expect"]))
        summary[role] = dict(start=start, end=end, seconds=end-start, renamed=changes,
                             self_test_samples=len(inputs))
    equal(b"E_VECTOR:" in material("usinglib", "probe.log"), True)
    equal(b'"checked":0' in material("usinglib", "probe2.log"), True)
    return summary
