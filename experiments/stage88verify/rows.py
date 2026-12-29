"""Adversarial shapes that resemble compact rows must never bypass schema checks."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage82delivery import read
from ..stage74.report import require
from ..stage88release.prepare import run, save
from ..stage88stream.ram import TABLES
from . import HERE, PROGRAMS
from .build import binary, identity

SOURCE = HERE.parents[1] / "examples/storage/ram.xdl"
ARGS = ["Ram.xdl", "-P", "W=2", "-P", "D=2"]
MISMATCH = "E_STALE_MAP: RTL map mismatch in definitions"
DUPLICATE = 'duplicate key "line"'
TOKEN = "SUBSTITUTE-88E-ROW"


def reverse(item):
    if isinstance(item, dict):
        return {k: reverse(v) for k, v in reversed(item.items())}
    if isinstance(item, list):
        return [reverse(v) for v in item]
    return item


def cases(good):
    yield "valid", json.dumps(good), None
    yield "reverse", json.dumps(reverse(good)), None
    escaped = json.dumps(good)
    for key in ("definitions", "netlists", "rtlil", "gates", "cells", "wires", "source", "line"):
        escaped = escaped.replace(json.dumps(key), '"\\u%04x%s"' % (ord(key[0]), key[1:]))
    require(json.loads(escaped) == good, "escaped field identity")
    yield "escaped", escaped, None
    for target, category in TABLES:
        template = deepcopy(good)
        rows = template["definitions"]["Ram"]["netlists"][target][category]
        key = min(rows)
        row = rows[key]
        rows[key] = TOKEN
        location = json.dumps(template)
        require(location.count(json.dumps(TOKEN)) == 1, "row marker")

        def altered(raw):
            return location.replace(json.dumps(TOKEN), raw)

        at = row["source"]
        first, second = ("type", "output") if category == "cells" else ("msb", "lsb")
        packed = [row["line"], row[first], row[second], at["line"], at["column"], at["end_column"]]
        require(at["column"] != at["end_column"], "need distinct source columns")
        extra = dict(at, future=1)
        prefix = target + "/" + category + "/"
        bad = {
            "packed": packed, "packed-source": dict(row, source=packed[-3:]),
            "null": None, "array": [row], "extra": dict(row, future=True),
            "missing": {k: v for k, v in row.items() if k != first},
            "substitute": {**{k: v for k, v in row.items() if k != second}, "other": row[second]},
            "source-extra": dict(row, source=extra),
            "source-swap": dict(row, source=dict(at, column=at["end_column"], end_column=at["column"])),
            "source-wrong-key": dict(row, source=dict(at, other=at["line"])),
            "string": dict(row, line=str(row["line"])),
            "bool": dict(row, line=True), "wide": dict(row, line=2**125 + 1),
            "float": dict(row, line=float(row["line"])),
            "private": dict(row, line={"$serde_json::private::Number": str(row["line"])}),
        }
        del bad["source-wrong-key"]["source"]["line"]
        for label, wrong in bad.items():
            yield prefix + label, altered(json.dumps(wrong)), MISMATCH
        # The last spelling restores the true integer. A map parser that
        # silently overwrites the first value would accept this input.
        for label, member in (("outer", row), ("source", at)):
            duplicate = r'{"\u006cine":0, ' + json.dumps(member)[1:]
            raw = json.dumps(row).replace(json.dumps(member), duplicate)
            require(json.loads(raw) == row, "ordinary overwrite must miss the duplicate")
            yield prefix + label + "-duplicate", altered(raw), DUPLICATE
            yield prefix + label + "-syntax", altered(raw) + " !", "trailing characters"
        # An earlier bad row must not hide any late invalid JSON, duplicate or depth error.
        rejected = altered(json.dumps(packed))[:-1]
        yield prefix + "late-duplicate", rejected + ', "top":"Ram"}', 'duplicate key "top"'
        yield prefix + "late-depth", rejected + ', "z":' + '['*128 + '0' + ']'*128 + '}', 'recursion limit'
        yield prefix + "restore", json.dumps(good), None


def collect(root):
    identity(root)
    programs = [binary(root, k) for k in "AB"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / ARGS[0]).write_bytes(SOURCE.read_bytes())
        maps = [subprocess.check_output([exe, *ARGS, "--emit", "netmap"], cwd=folder, timeout=15)
                for exe in programs]
        require(maps[0] == maps[1], "base map changed")
        tree = json.loads(maps[0])
        records = {}
        for key, raw, expected in cases(tree):
            path = folder / "test"
            path.write_text(raw)
            a, b = [run(folder, [exe, *ARGS, "--verify-map", "test"]) for exe in programs]
            require(a == b and key not in records, (key, a, b))
            code, out, err = a
            if expected is None:
                require(code == 0 and not err and json.loads(out) ==
                        dict(ok=True, top="Ram", verified=["map"]), (key, a))
            else:
                require(code == 1 and not out and expected in err, (key, a, expected))
            records[key] = dict(input=digest(path), expected=expected, reply=a)
        print("row shapes", len(records), flush=True)
        return dict(programs=PROGRAMS, source=digest(SOURCE), map=sha256(maps[0]).hexdigest(), rows=records)


def seed(root):
    # Keep one unmodified reference map so offline review can reconstruct
    # all mutations with exactly the path spelling and key order used.
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / ARGS[0]).write_bytes(SOURCE.read_bytes())
        raw = subprocess.check_output([binary(root, "A"), *ARGS, "--emit", "netmap"],
                                      cwd=folder, timeout=15)
        require(sha256(raw).hexdigest() == read(root / "rows.json.gz")["map"], "changed fixture")
        save(root / "seed.json.gz", json.loads(raw))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    root = cli.parse_args().root.resolve()
    save(root / "rows.json.gz", collect(root))
    seed(root)
