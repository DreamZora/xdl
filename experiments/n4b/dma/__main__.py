"""Verify the N4b master against a deterministic target and complete writes."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...n4a.engine.hardware import verify
from ...r6c.protocol import check
from ...stage6a.oracle import vectors_text
from ...stage7d.measure import digest, version
from . import GRAPH, INPUTS, OUTPUTS, PLAN, SOURCE, TOP, stage_sources
from .audit import check as audit
from .vectors import suite


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--quick", action="store_true", help="skip hardware")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() in (binary, SOURCE, PLAN):
        parser.error("choose a separate output path")
    rows, starts = suite()
    report = dict(compiler=digest(binary), samples=len(rows), starts=starts, protocol=check(rows),
                  tools=[version(binary, "--version")])
    with TemporaryDirectory(prefix="xumi-n4b-dma-") as temp:
        work = Path(temp)
        files = stage_sources(work)
        cmd = [binary, files[0].name, *[arg for f in files[1:] for arg in ("--lib", f.name)]]
        report["sources"] = {f.name: digest(f) for f in files}
        path = work/"vectors.jsonl"
        path.write_text(vectors_text(SimpleNamespace(vectors=rows)))
        report["vectors_sha256"] = digest(path)
        observed = simulation(work, cmd, "interpreter", rows)
        if check(observed) != report["protocol"]:
            raise ValueError("observed handshake accounting differs")
        report["effects"] = audit(observed, starts)
        print("interpreter", len(observed), "cycles PASS", flush=True)
        if not args.quick:
            report["tools"].extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
            report["hardware"] = verify(work, cmd, rows, args.jobs, top=TOP,
                                        inputs=INPUTS, outputs=OUTPUTS, graph=GRAPH)
    if report["compiler"] != digest(binary) or report["sources"][SOURCE.name] != digest(SOURCE):
        raise ValueError("compiler or DMA changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
