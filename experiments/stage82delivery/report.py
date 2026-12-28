"""Validate every attempted pair and independently collected memory peaks."""
import argparse
import gzip
import json
from pathlib import Path

from . import HERE, decide, read, require
from .memory import summary


def collect(folder):
    dirs = sorted(path for path in folder.glob("run*") if path.is_dir())
    records = []
    for i, path in enumerate(dirs, 1):
        require(path.name == f"run{i}", "missing run")
        require(sorted(p.name for p in path.iterdir()) == ["1.json.gz", "2.json.gz"], "missing window")
        records.append([read(path/f"{j}.json.gz") for j in (1, 2)])
    result = decide(records)
    result["memory"] = summary(read(folder/"rss.json"))
    return result


def pack(source, dst):
    dst.mkdir(parents=True)
    for path in sorted(source.glob("run*")):
        if path.is_dir():
            target = dst/path.name
            target.mkdir()
            for item in path.iterdir():
                require(item.name in ("1.json", "2.json"), "unexpected input")
                (target/(item.name+".gz")).write_bytes(gzip.compress(item.read_bytes(), mtime=0))
    (dst/"rss.json").write_bytes((source/"rss.json").read_bytes())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=HERE)
    cli.add_argument("--pack", type=Path)
    args = cli.parse_args()
    if args.pack:
        pack(args.pack, args.folder)
    print(json.dumps(collect(args.folder), sort_keys=True, indent=2))
