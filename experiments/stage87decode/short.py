"""Additional 102-round short sessions. No long replay between startup and failure."""
import argparse
import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, order
from ..stage83legacy import read
from . import CASES, HERE, STATIC, Fixture
from .__main__ import prepare, sample


def schedule():
    for cpu in (10, 12):
        for i in range(1, 103):
            pos = (i-1) % len(CASES)
            for name in CASES[pos:] + CASES[:pos]:
                for k in order(0, i):
                    yield cpu, i, name, "fast" if k == "test" else k


def collect(work, base, llvm, out):
    initial = read(HERE / "samples.json.gz")
    tools = {k: work / k for k in initial["build"]["builds"]}
    tools.update(base=base, repeat=base, llvm=llvm, orc=llvm)
    ids = dict(base=STATIC, repeat=STATIC, llvm=initial["llvm"], orc=initial["llvm"],
               **{k: v["compiler"] for k, v in initial["build"]["builds"].items()})
    data = dict(tools=ids, loads={}, samples=[])
    with TemporaryDirectory() as temp:
        root = Path(temp)
        require({k: digest(v) for k, v in tools.items()} == ids, "program identity")
        cases = {}
        for name in CASES:
            folder = root / name
            folder.mkdir()
            case = cases[name] = Fixture(name, folder)
            require(initial["inputs"][name] == case.info and
                    prepare(folder, case, tools) == initial["checks"][name], "changed controls")
        for cpu, i, name, label in schedule():
            if os.sched_getaffinity(0) != {cpu}:
                os.sched_setaffinity(0, {cpu})
            data["loads"].setdefault(f"{cpu}.{i}", os.getloadavg())
            row = sample(root / name, cases[name], tools[label], label, (2,))
            data["samples"].append(dict(cpu=cpu, round=i, case=name, label=label, **row))
    require({k: digest(v) for k, v in tools.items()} == ids, "program identity")
    with out.open("xb") as f:
        f.write(gzip.compress(encode(data), mtime=0))
    print(len(data["samples"]), "processes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("work", "base", "llvm"):
        cli.add_argument(arg, type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    collect(args.work.resolve(), args.base.resolve(), args.llvm.resolve(), args.out)
