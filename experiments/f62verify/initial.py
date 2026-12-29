"""Describe the first 1.0.1 recording by predecessor and time without new sampling."""
from collections import defaultdict
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage87decode.report import distribution
from ..stage87mixed.__main__ import CPUS
from .report import review

HERE = Path(__file__).resolve().parent / "initial"
COMPILER = "435753679542f7fb3eb21c759107b3742413fc41352154c8e3b70876067e2e4f"
ORC = "cabe213820000de6dbe8291155c6d72e129da559abd77da32e6ec37cd1178e66"
MANIFEST = "ae59103350048a757308c724951f1a3968ef6f6d34482faf73ea6e2c6987cbf5"
PIPELINE = ("pipe", "event", "held")


def explain(data):
    for case in PIPELINE:
        require(data["timed"][case]["source"] == data["timed"]["pipe"]["source"]
                and data["inputs"][case]["files"]["Pipeline.xdl"]
                == data["inputs"]["pipe"]["files"]["Pipeline.xdl"], "different first request")
    rows = defaultdict(list)
    for cpu in CPUS:
        previous = None
        for i, row in enumerate(r for r in data["samples"] if r["cpu"] == cpu):
            # The two reference launches in this recording shared a path and an inode.
            label = "B" if row["label"] == "fast" else "AR"
            if row["case"] in PIPELINE:
                pred = "start" if previous is None else "same" if label == previous else "changed"
                keys = ("previous."+pred, "case."+row["case"], f"slot.{1+i%3}",
                        f"order.{1+i//3%5}", f"block.{1+(row['round']-1)//17}")
                for k in keys:
                    rows[f"{cpu}.{k}.{label}"].append(row["timings"]["source"])
            previous = label  # Include non-Pipeline launches in physical order.
    return {k: dict(count=len(group), **{field: distribution([r[field] for r in group])
                                         for field in ("wall", "first", "cpu", "wait")})
            for k, group in rows.items()}


def initial():
    require(digest(HERE / "manifest.json") == MANIFEST, "initial manifest")
    verified = review(HERE, COMPILER, ORC)
    verified["source_groups"] = explain(read(HERE / "mixed.json.gz"))
    return verified


if __name__ == "__main__":
    print(encode(initial()).decode(), end="")
