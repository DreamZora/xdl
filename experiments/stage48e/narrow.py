"""Inspect distance logic only after preserving the full validity decision."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from .runner import HERE, LIB, cases, run


def reduce_width(source, rotate, upper):
    limit = "W - 1" if rotate else "W - N"
    amount = "amount" if rotate else "offset"
    check = f"let ok = {amount} <= {limit}"
    prefix = f"let distance = slice({amount}, bits({limit}) - 1, 0)"
    replacement = check
    if upper:
        replacement = f"let ok = (shr({amount}, bits({limit})) == 0) & (distance <= {limit})"
    body = edit(source, check, prefix+"\n    "+replacement)
    before, after = body.split(replacement)
    return before + replacement + after.replace(amount, "distance")


def probe(compiler, orc, jobs):
    saved = json.loads((HERE/"results.json").read_bytes())["cases"]
    output = dict(tools=dict(compiler=digest(compiler), orc=digest(orc)), cases={})
    with TemporaryDirectory(prefix="narrow-48e-") as temp:
        tasks = []
        for mode in ("narrow", "upper"):
            folder = Path(temp)/mode
            folder.mkdir()
            for name in ("XRotate", "XWindow"):
                path = name+".xum"
                source = (LIB.parent/path).read_text()
                (folder/path).write_text(reduce_width(source, name == "XRotate", mode == "upper"))
            for case in cases():
                if case.name in ("XRotate", "XWindow") and case.params["W"] in (1, 17, 64):
                    tasks.append((case, folder))

        def check(item):
            case, folder = item
            key, row = run((case, "library"), compiler, orc, folder/"words.xum", False)
            old = saved[key]
            for part in ("samples", "vectors", "engines"):
                require(row[part] == old[part], f"{key} changed {part}")
            return case.key+"/"+folder.name, row

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            output["cases"].update(pool.map(check, tasks))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    report = probe(args.compiler.resolve(), args.orc.resolve(), args.jobs)
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE/"narrow.json").read_bytes())
        require(dict(prior, tools=report["tools"]) == report, "distance evidence changed")


if __name__ == "__main__":
    main()
