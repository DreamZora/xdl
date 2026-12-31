"""Replay the hand-authored traces against both IDS configurations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest
from . import vectors

DMA = Path(__file__).resolve().parents[3] / "examples/dma"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    files = [DMA / name for name in ("DmaPair.xum", "DmaPlan.xum")]
    if args.json and args.json.resolve() in [*files, *engines.values()]:
        cli.error("use a separate report path")
    hashes = {k: digest(p) for k, p in engines.items()}
    sources = {p.name: digest(p) for p in files}
    report = dict(sources=sources, engines=hashes, runs={})
    for count in (1, 2):
        rows = vectors(count)
        text = vectors_text(SimpleNamespace(vectors=rows))
        with TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "vectors.jsonl").write_text(text)
            for engine, compiler in engines.items():
                cmd = [compiler, files[0], "--lib", files[1], "-P", f"IDS={count}"]
                simulation(work, cmd, engine, rows)
        report["runs"][count] = dict(samples=len(rows), vectors_sha256=sha256(text.encode()).hexdigest())
        print(f"IDS={count}", len(rows), "samples", *engines, "PASS")
    if hashes != {k: digest(p) for k, p in engines.items()} or sources != {p.name: digest(p) for p in files}:
        raise ValueError("compiler or source changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
