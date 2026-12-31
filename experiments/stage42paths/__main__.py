"""Fresh device evidence for each compiler, emitted format and firmware image."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from . import CASES, HERE, compile_case, digest, require
from .audit import compare_rebuild, validate
from .flow import ecp5, hx1k, prepare_tools
from .negative import faults


def build(base, compilers, jobs):
    base.mkdir(parents=True)
    hx, ecp, tools = prepare_tools(base)
    hashes = {key: digest(file) for key, file in compilers.items()}

    def worker(case):
        depth, variant, image = case
        work = base/f"{depth}-{variant}-{image}"
        row, trace, read = compile_case(work, *case, compilers)
        row["targets"] = dict(hx1k=hx1k(work, depth, read, trace, *hx), **ecp5(work, read, trace, *ecp))
        (work/"case.json").write_text(json.dumps(row, indent=2, sort_keys=True)+"\n")
        print(work.name, {name: item["status"] for name, item in row["targets"].items()}, flush=True)
        return row

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(worker, CASES))
    negative = faults(base, hx[0], ecp[0])
    require(hashes == {key: digest(file) for key, file in compilers.items()}, "compiler changed")
    require(prepare_tools(base)[2] == tools, "tool changed")
    tools["compilers"] = hashes
    return dict(cases=rows, tools=tools, negative=negative)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rtl", type=Path, default=Path("target/forward/release/xumi"))
    parser.add_argument("--word", type=Path, default=Path("target/word/release/xumi"))
    parser.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    comparisons = parser.add_mutually_exclusive_group()
    comparisons.add_argument("--compare", action="store_true", help="require identical programs")
    comparisons.add_argument("--compare-rebuild", action="store_true",
                             help="allow only different compiler identities")
    args = parser.parse_args()
    base = args.out.resolve()
    compilers = dict(default=args.compiler.resolve(strict=True),
                     forward_sv=args.rtl.resolve(strict=True), forward_il=args.word.resolve(strict=True))
    result = build(base, compilers, args.jobs)
    (base/"results.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare or args.compare_rebuild:
        changed = compare_rebuild(result, json.loads((HERE/"results.json").read_bytes()))
        print("different compiler builds", changed)
        require(not changed or args.compare_rebuild, "different compiler identities")
    else:
        validate(result)


if __name__ == "__main__":
    main()
