"""Isolate a specialization from the actual Word / Select exports before flattening."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .runner import FORMATS, HERE, LIB, PUBLIC, prepare
from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage13.hardware import logic
from ..syntax.verify_rtl import ROOT, run


def measure(exe, name, params, target, before):
    with TemporaryDirectory(prefix="xumi-coding-resource-") as directory:
        work = Path(directory)
        cmd, _ = prepare(work, exe, name)
        if before:
            (work/LIB/"XOneHotEncode.xum").write_bytes((ROOT/HERE/"ref/XOneHotEncode.xum").read_bytes())
        for k, v in params.items():
            cmd += ["-P", f"{k}={v}"]
        net = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
        text = success(invoke(work, cmd, "--emit", target))
        source = work/"source"
        source.write_text(text)
        require(digest(source) == net["outputs"][target]["sha256"], "stale export")
        read = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(target, "read_rtlil")
        costs = {}
        for site in net["definitions"][name]["instances"].values():
            top = site["definition"]
            short = top.split("$$")[1].split("$")[0]
            require(short in PUBLIC, "unexpected component")
            if before and short != "XOneHotEncode":
                continue
            run(work, "yosys", "-q", "-p", f"{read} source; synth -flatten -noabc -top {top}; "
                "check -assert; scc -expect 0; write_json mapped.json")
            modules = json.loads((work/"mapped.json").read_bytes())["modules"]
            require(list(modules) == [top], "unexpected top")
            cost = logic(modules[top])
            require(cost["flops"] == 0, "unexpected state")
            costs[short] = [cost["combinational"], cost["depth"]]
        return dict(source=digest(source), costs=costs)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=4)
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    examples = [("Word", dict(W=w)) for w in (8, 64)] + [
        ("Select", dict(N=n, W=w)) for n, w in ((4, 8), (16, 65))]
    results = {}
    stamp = digest(exe)
    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        jobs = {}
        for name, params in examples:
            key = name + "".join(f"_{k}{v}" for k, v in params.items())
            for fmt in FORMATS:
                jobs[f"{key}/{fmt}"] = pool.submit(measure, exe, name, params, fmt, False)
                if name == "Word":
                    jobs[f"ref/{key}/{fmt}"] = pool.submit(measure, exe, name, params, fmt, True)
        for key, value in jobs.items():
            results[key] = value.result()
    require(digest(exe) == stamp, "compiler changed during measurement")
    report = dict(compiler=stamp, yosys=version("yosys", "-V"), results=results,
                  reference=digest(ROOT/HERE/"ref/XOneHotEncode.xum"))
    text = json.dumps(report, indent=2, sort_keys=True)
    if opts.compare:
        require((ROOT/HERE/"cost.json").read_text() == text+"\n", "different standalone cost")
    print(text)


if __name__ == "__main__":
    main()
