"""Rebuild twelve caller mappings, simulated pins, endpoint tables and all cuts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, require
from ..stage30c import FORMATS
from ..stage30c.measure import load
from ..stage41b import caller
from ..stage41replay import replay
from . import HERE, dispatch, libraries
from .measure import execute
from .pipe import fixed, arithmetic
from .report import MODES, compare, summarize

DESIGNS = {"base": (dispatch, (2, 3)), "active": (caller, (2, 3)), "fixed": (fixed, (3, 4))}


def tools(compiler):
    return {"xumi": digest(compiler), **{name: digest(Path(shutil.which(name)))
            for name in ("yosys", "yosys-abc", "sta", "iverilog", "vvp")}}


def collect(root, binaries):
    runs, changes, values = {}, {}, {}
    for group, (_, lags) in DESIGNS.items():
        for lag, fmt in product(lags, FORMATS):
            name = f"{lag}-{fmt}"
            key = group+"/"+name
            row, slacks = summarize(root/key)
            require((row["fmt"], row["lag"]) == (fmt, lag), "E_INPUT", key)
            runs[key] = row
            if group == "base":
                values[name] = slacks
            if group == "active":
                changes[name] = {c: {m: compare(values[name][c], slacks[c], m) for m in MODES} for c in LIBRARIES}
    return dict(tools=binaries, libraries=LIBRARIES, runs=runs, changes=changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 13))
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    binaries = tools(compiler)
    models = libraries(args.liberty)
    root = Path(mkdtemp(prefix="caller-", dir="target")).resolve()
    print(root, flush=True)

    def simulate(pair):
        lag, work = pair
        result = arithmetic(work) if work.parent.name == "fixed" else replay(work, lag)
        (work/"replay.json").write_bytes(encoded(result))

    for group, (create, lags) in DESIGNS.items():
        folder = root/group
        folder.mkdir()
        cases = list(product(lags, FORMATS))
        execute(folder, create, compiler, models, cases, args.jobs)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            list(pool.map(simulate, [(lag, folder/f"{lag}-{fmt}") for lag, fmt in cases]))
    report = collect(root, binaries)
    require(tools(compiler) == binaries, "E_TOOL", "tools changed")
    (root/"results.json").write_bytes(encoded(report))
    if args.compare:
        archive = load(HERE/"results.json")
        print("different compiler build", archive["tools"]["xumi"] != binaries["xumi"])
        archive["tools"]["xumi"] = binaries["xumi"]
        require(report == archive, "E_DRIFT", root)


if __name__ == "__main__":
    main()
