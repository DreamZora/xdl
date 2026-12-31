"""Rebuild both library callers and freeze old parser diagnostics and hardware."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import address, apps, products, wide
from ..evidence import read_json
from ..evidence_output import new_report, save_report
from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..stage46b.runner import simulate
from ..stage46h.runner import EX, HERE as REF, IMPORT, LIB, MEMBERS, REVISION, source, source_digests
from ..syntax.verify_rtl import ROOT

HERE = Path("experiments/stage50hw")
LIBRARY = [LIB/f"{name}.xum" for name in ("product", *MEMBERS)]
APPS = {c.name: c for c in apps()}
SOURCES = {n: HERE / f"{n}.xum" for n in (*APPS, "Products", "Nested")}
OLD = dict(Fir5=EX/"Fir5.xum", Products=EX/"Products.xum", BlockAddress=HERE/"library/BlockAddress.xum")
PAIRS = [(1, 65), (65, 1), (3, 4), (8, 8), (8, 17), (17, 8), (64, 64), (65, 65)]


def paired():
    return [*APPS.values(), *(products(a, b) for a, b in PAIRS)]


def copy(work, paths):
    for path in paths:
        (work/path).parent.mkdir(parents=True, exist_ok=True)
        (work/path).write_bytes((ROOT/path).read_bytes() if path.is_relative_to(HERE) else source(path))


def stages(cmd, case):
    args = list(cmd)
    for k, v in case.params.items():
        args += ["-P", f"{k}={v}"]
    return args


def inventory():
    original = source_digests([*LIBRARY, OLD["Products"], OLD["Fir5"]])
    local = {str(p): digest(ROOT/p) for p in (OLD["BlockAddress"], *SOURCES.values())}
    return original | local


def old_refusals(exe):
    with TemporaryDirectory(prefix="xumi-50-old-") as tmp:
        work = Path(tmp)
        copy(work, [*LIBRARY, *SOURCES.values(), OLD["Products"]])
        result = {n: refusal(work, [exe, p], "E_CALL", "smul/2" if n in ("Fir5", "Nested") else "umul/2")
                  for n, p in SOURCES.items()}
        result["library-b66"] = refusal(work, [exe, OLD["Products"], "--library", IMPORT, "-P", "B=66"],
                                         "E_CONSTRAINT", "B <= 65")
        return result


def library(exe, jit, case, quick=False):
    with TemporaryDirectory(prefix="xumi-50-lib-") as tmp:
        work = Path(tmp)
        files = [OLD[case.name], *LIBRARY]
        copy(work, files)
        args = stages([exe, str(files[0]), "--library", IMPORT], case)
        (work/"vectors.jsonl").write_text(vectors_text(case))
        expected = {str(p): digest(work/p) for p in files}
        meta = json.loads(success(invoke(work, args, "--emit", "netmap")))
        require(meta["sources"] == expected, "unexpected library files")
        graph = {name: {n: v["definition"] for n, v in unit["instances"].items()}
                 for name, unit in meta["definitions"].items()}
        require(len(graph[case.name]) == dict(Products=2, Fir5=5, BlockAddress=1)[case.name],
                "changed library calls")
        engines = {"interpreter": simulate(work, args, case, "interpreter", None)}
        orc = [jit, *args[1:]]
        if case.params.get("A") == 65:
            width = max(129, 65+case.params["B"])
            engines["orc"] = refusal(work, [*orc, "--sim", "vectors.jsonl", "--engine", "orc"],
                                     "E_TARGET", f"got {width} bits")
        else:
            engines["orc"] = simulate(work, orc, case, "orc", None)
        costs = {}
        if not quick:
            for fmt in FORMATS:
                text = success(invoke(work, args, "--emit", fmt))
                require("cell $mul " not in text, "unexpected multiplier cell")
                if wide.wide(case):
                    costs[fmt] = wide.hardware(work, case, graph, fmt, text)
                else:
                    costs[fmt] = replay(work, case, graph, fmt, text, None, case.state_bits)
                    if case.key == "Products_A8_B8":
                        wide.packed(json.loads((work/"mapped.json").read_bytes())["modules"][case.name], case)
        return dict(samples=len(case.vectors), vectors=digest(work/"vectors.jsonl"), engines=engines,
                    cost=costs, outputs={k: row["sha256"] for k, row in meta["outputs"].items()})


def parser(description):
    cli = argparse.ArgumentParser(description=description)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--orc", type=Path, required=True)
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    cli.add_argument("--json", type=new_report)
    cli.add_argument("--compare", action="store_true")
    return cli


def tools(opts):
    data = dict(compiler=digest(opts.compiler), orc=digest(opts.orc))
    if not opts.quick:
        data.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    return data


def main():
    opts = parser(__doc__).parse_args()
    exe, jit = (p.resolve(strict=True) for p in (opts.compiler, opts.orc))
    inputs, sources = tools(opts), inventory()
    rejected = old_refusals(exe)

    def process(case):
        result = library(exe, jit, case, opts.quick)
        print(case.key, result["samples"], result["engines"], result["cost"], flush=True)
        return case.key, result

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        results = dict(pool.map(process, paired()))
    if not opts.quick:
        prior = read_json(REVISION, REF/"results.json")["cases"]
        for key, row in results.items():
            if key != "BlockAddress":
                require(all(prior[key+"/group"][k] == v for k, v in row.items()),
                        f"{key}: changed 46h baseline")
    require(tools(opts) == inputs and inventory() == sources, "changed hardware inputs")
    report = dict(cases=results, rejected=rejected, tools=inputs, files=sources,
                  traffic=address()[1], fir_samples=len(APPS["Fir5"].vectors))
    text = json.dumps(report, sort_keys=True, indent=2)+"\n"
    if opts.compare:
        require((ROOT/HERE/"baseline.json").read_text() == text, "library comparison changed")
    if opts.json:
        save_report(opts.json, text)


if __name__ == "__main__":
    main()
