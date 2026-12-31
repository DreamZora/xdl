"""Measure complete CLI processes separately from edit pairs and HDL tools."""
import argparse
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..baselines.measure import cli_cost
from ..interconnect.measure import inventory
from ..stage7a.runner import invoke, success
from ..stage7d.interactive import percentiles
from ..stage7d.measure import digest
from .hardware.structure import GRAPH
from .oracle import corpus
from .project import materialize


def measure(work, binary):
    compiler = digest(binary)
    cmd = materialize(work, binary)
    (work / "clock.xdlt").write_text("timing for Conv { clock clk = 10ns }\n")
    ir, mapping, timing = [json.loads(success(invoke(work, cmd, "--timing", "clock.xdlt",
                                                    "--emit", kind, timeout=120)))
                           for kind in ("ir", "netmap", "timing")]
    counts = inventory(ir, mapping, timing, "Conv", GRAPH, 44, {"Mul8", "Quant"})
    counts["memory_bits"] = sum(bank["width"] * bank["depth"]
                                for unit in ir["definitions"].values()
                                for bank in unit.get("memories", {}).values())
    if counts["memory_bits"] != 512 or counts["register_bits"] != 2616:
        raise ValueError("unexpected state size")
    rows, _ = corpus(quick=True)
    vectors = [(r["inputs"], r["after"], r["before"]) for r in rows]
    stats = cli_cost(work, cmd, mapping, vectors, 11)
    if digest(binary) != compiler:
        raise ValueError("compiler changed during measurement")
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    return dict(cpu=cpu, kernel=platform.release(), python=platform.python_version(),
                compiler_sha256=compiler, counts=counts, sources=mapping["sources"], **stats)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", type=Path)
    mode.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        result = json.loads(args.summary.read_text())
    else:
        binary = args.compiler.resolve(strict=True)
        with TemporaryDirectory() as tmp:
            result = measure(Path(tmp), binary)
        if args.json:
            if args.json.resolve() == binary:
                parser.error("report path must differ from compiler")
            args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(result["counts"])
    for name, record in result["cold"].items():
        print(name, "P50/P95 ms", *(round(t / 1e6, 3) for t in percentiles(record["ns"])),
              "peak KiB", max(record["peak_kib"]))


if __name__ == "__main__":
    main()
