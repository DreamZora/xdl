"""Bind the three reviewed scenarios, map both Xumi outputs and query real STA paths."""
import argparse
import json
from pathlib import Path
from tempfile import mkdtemp

from ...stage7d.measure import digest
from ...syntax.verify_rtl import run
from . import CHAINS, HERE, SCENARIOS, require
from .analyze import FAULTS, analyze
from .mapping import LIBRARY, LIB_DIGEST, export, synthesize


def execute(work, compiler, libs):
    tools = dict(xumi_sha256=digest(compiler), sta=run(work, "sta", "-version").strip(),
                 yosys=run(work, "yosys", "-V").strip(), abc=run(work, "yosys-abc", "-q", "version").strip(),
                 iverilog=run(work, "iverilog", "-V").splitlines()[0])
    timing, meta = export(work, compiler, libs)
    branches = {}
    for fmt in ("v", "rtlil"):
        pins, edges = synthesize(work, fmt, meta)
        records = {label: analyze(work/fmt, label, timing, pins) for label in (*SCENARIOS, *FAULTS)}
        branches[fmt] = dict(paths=pins, divided_ps=edges, runs=records,
                             mapped_sha256=digest(work/fmt/"mapped.v"), source_sha256=digest(work/f"event.{fmt}"))
    for name in SCENARIOS:
        a, b = [branches[f]["runs"][name] for f in ("v", "rtlil")]
        require(a["waived"] == b["waived"] and a["checks"].keys() == b["checks"].keys(),
                "BRANCH", name)
        for key, check in a["checks"].items():
            other = b["checks"][key]
            require(all(check[k] == other[k] for k in ("capture_ns", "launch_ns", "status")),
                    "BRANCH", key)
    inputs = {key: digest(work/key) for key in
              ("event.xum", "inputs.xumt", "divided.xumt", "inputs.v", "divided.v")}
    inputs.update({key: digest(HERE/key) for key in ("scenarios.toml", "query.tcl", "edges.v")})
    require(digest(compiler) == tools["xumi_sha256"], "CHANGED", "compiler")
    return dict(tools=tools, inputs=inputs, library=LIBRARY, liberty_sha256=LIB_DIGEST,
                timing=timing, domains=meta["domains"], logical={k: list(v) for k, v in CHAINS.items()},
                scenarios=SCENARIOS, branches=branches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--libs", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    parent = Path("target/clock-relations")
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(dir=parent, prefix="run-")).resolve()
    print(work, flush=True)
    report = execute(work, compiler, args.libs.resolve(strict=True))
    (work/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        recorded = json.loads((HERE/"results.json").read_bytes())
        # Rebuilt compiler binaries may differ. All emitted bytes remain pinned.
        recorded["tools"]["xumi_sha256"] = report["tools"]["xumi_sha256"]
        require(report == recorded, "ARCHIVE", work/"results.json")
    for fmt, branch in report["branches"].items():
        for name, result in branch["runs"].items():
            print(fmt, name, result["rejected"] if "rejected" in result else
                  f"{len(result['checks'])} checks, {len(result['waived'])} waived, "
                  f"unresolved={result['unresolved']}")


if __name__ == "__main__":
    main()
