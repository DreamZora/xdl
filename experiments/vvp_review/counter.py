"""Two-cycle N4 testbench counter probe, with and without a public loop variable."""
import argparse
import json
from pathlib import Path
import subprocess

from xumi_tools.process import execute
from ..n4a.hardware.bench import bench

INDEX = Path(__file__).with_name("index.vlt")


def probe(out):
    out.mkdir(parents=True)
    (out / "dut.v").write_text("module Toy(input clk, input a, output y); assign y=a; endmodule\n")
    (out / "tb.v").write_text(bench({"a": 1}, {"y": 1}, 2, top="Toy"))
    (out / "trace.hex").write_text("0\n7\n")
    (out / INDEX.name).write_bytes(INDEX.read_bytes())
    report = {"version": subprocess.check_output(["verilator", "--version"], text=True).strip()}
    for label, extra in [("default", []), ("observed", [INDEX.name])]:
        sources = [*extra, "dut.v", "tb.v"]
        build = execute(out, "verilator", "--binary", "--timing", "--threads", "1",
                        "-j", "2", "--top-module", "tb", "-o", "../replay", *sources,
                        inputs=sources, outputs=["replay"], records=out / label, timeout=300)
        if build.status != "ok":
            raise ValueError(f"build failed, see {build.directory}")
        trial = execute(out, build.directory / "work/replay", inputs=["trace.hex"],
                        records=out / label, timeout=60)
        generated = [line.strip() for path in (build.directory / "work/obj_dir").glob("*.cpp")
                     for line in path.read_text().splitlines() if "PASS " in line]
        if trial.status != "ok" or trial.log("stderr"):
            raise ValueError(f"simulation failed, see {trial.directory}")
        report[label] = dict(first_line=trial.log("stdout").splitlines()[0],
                             literal_zero=any('"PASS 0' in line for line in generated))
    (out / "counter.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if report["observed"]["first_line"] != "PASS 2":
        raise ValueError("counter did not preserve the loop trip count")
    print(report)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    probe(cli.parse_args().out)
