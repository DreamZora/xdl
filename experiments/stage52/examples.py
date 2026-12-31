"""Run new manual listings and alternate library bindings through the selected compiler."""
import argparse
from itertools import product
import json
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1
from ..stage51.snippets import listing
from .fixtures import copy_source, copy_fixture


def check(root, exe, engine, source, samples, *options):
    rows = root / "rows.jsonl"
    with rows.open("w") as stream:
        for inputs, expected in samples:
            print(json.dumps(dict(inputs=inputs, expect=expected)), file=stream)
    lines = check_output([exe, source, *options, "--engine", engine, "--sim", rows,
                          "--batch-size", "7"], timeout=45).splitlines()
    if json.loads(lines.pop()) != dict(status="ok", samples=len(samples),
                                      checked=len(samples), engine=engine):
        raise ValueError((source, "summary"))
    for i, (line, (_, expected)) in enumerate(zip(lines, samples, strict=True), 1):
        if json.loads(line) != dict(sample=i, before=None, after=expected):
            raise ValueError((source, engine, i))
    print(source.stem, engine, len(samples))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jit", type=Path)
    args = parser.parse_args()
    reports = [(dict(op=op, sample=x), dict(code=x if op < 3 else 16))
               for op, x in product(range(4), range(16))]
    links = [(dict(src_valid=v, src_data=x, dst_ready=r), dict(dst_valid=v, dst_data=x, src_ready=r))
             for x, v, r in product(range(256), range(2), range(2))]
    counts = [(dict(data_in=x), dict(count=x.bit_count())) for x in range(256)]
    with TemporaryDirectory() as work:
        root = Path(work)
        count = copy_source(V1 / "examples/native/CountTop.xdl", root)
        library = copy_fixture(V1 / "stdlib", root / "stdlib")
        for engine, exe in (("interpreter", args.compiler), ("orc", args.jit)):
            if exe is None:
                continue
            for name, rows in (("Report", reports), ("LinkPass", links)):
                source = root / (name + ".xum")
                source.write_text(listing(name))
                check(root, exe, engine, source, rows)
            for binding in ("std", "native"):
                check(root, exe, engine, count, counts,
                      "--library", f"std.coding={library}/{binding}/coding.xum")


if __name__ == "__main__":
    main()
