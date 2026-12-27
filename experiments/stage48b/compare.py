"""Prove that the paired netmap revisions differ only by duplicate wire records."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke, success
from ..stage8a.tracking import DIRECT, FORMATS
from . import check
from .models import SPEC, digest, prepare
from .tracking import inspect, remove_aliases


def read(work, compiler, key, variant, bad):
    cmd = prepare(work, compiler, key, variant, bad)
    outputs = {fmt: success(invoke(work, cmd, "--emit", fmt)) for fmt in FORMATS}
    summary = inspect(work, cmd, SPEC[key], outputs)
    raw = (work / "map.json").read_bytes()
    netmap = json.loads(raw)
    duplicates = remove_aliases(netmap["definitions"])
    check.require(duplicates == summary.pop("duplicates", dict.fromkeys(DIRECT, 0)),
                  "different duplicate counts")
    return netmap, digest(raw), duplicates, summary, {k: digest(v.encode()) for k, v in outputs.items()}


def collect(root, old, fixed):
    result = dict(old=digest(old.read_bytes()), fixed=digest(fixed.read_bytes()))
    for key in SPEC:
        folder = root / key
        folder.mkdir()
        group = result[key] = {}
        for variant in check.VARIANTS[key]:
            for bad in (False, True):
                name = variant + ("-bad" if bad else "")
                before = read(folder / (name + "-old"), old, key, variant, bad)
                after = read(folder / (name + "-fixed"), fixed, key, variant, bad)
                check.require(before[0] == after[0] and before[3:] == after[3:],
                              f"{key}/{name}: changed circuit, RTL, direct output, or location")
                generated = before[3].get("generated", 0)
                check.require((variant == "explicit") == (generated == 0), name)
                check.require(before[2] == dict.fromkeys(DIRECT, generated) and not any(after[2].values()),
                              f"{key}/{name}: unexpected duplicate inventory")
                group[name] = dict(old_map=before[1], fixed_map=after[1], generated=generated,
                                   outputs=after[4], removed=before[2], remaining=after[2])
                print(key, name, before[2], "->", after[2], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, required=True, help="original word-ops compiler")
    parser.add_argument("--compiler", type=Path, required=True, help="compiler with unique locations")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = collect(Path(tmp), args.compare.resolve(), args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        expected = check.load("compare")
        for field in ("old", "fixed"):
            print(field, result[field], "archive", expected[field])
        check.require(all(expected[k] == result[k] for k in SPEC), "paired outputs or maps changed")


if __name__ == "__main__":
    main()
