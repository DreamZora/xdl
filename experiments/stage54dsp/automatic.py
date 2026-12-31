"""Re-place all ten original automatic baselines with the characterized DSP arcs."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..stage53db.__main__ import FLAGS, parameters, read, run, verify
from .__main__ import HERE, digest


def compare_routes(build, icestorm, patched, out):
    codes, tables = read(icestorm)
    reference = json.loads((HERE / "results.json").read_bytes())["routes"]
    routes = {}
    out.mkdir(parents=True)
    for op in ("umul", "smul"):
        for seed in (41, 1, 7, 19, 83):
            key = f"{op}/auto-{seed}"
            stock = build / key
            setup = stock / "setup.json"
            net = stock / "net.json"
            require(digest(setup) == reference[key], f"{key}: unexpected stock run")
            baseline = json.loads(setup.read_bytes())
            require(baseline["seed"] == seed and baseline["layout"] == "auto"
                    and baseline["period_ps"] == 20000 and baseline["native_fmax"] == {}
                    and digest(net) == baseline["input"] == baseline["products"]["net.json"],
                    f"{key}: changed input or placement constraints")
            block = baseline["block"]
            work = out / key
            work.mkdir(parents=True)
            flags = FLAGS.copy()
            flags[flags.index("--seed") + 1] = str(seed)
            log = run(work, patched, *flags, "--json", net, timeout=90)
            (work / "route.log").write_text(log)
            checked = verify(work, tables[block], parameters(codes[block]))
            require(checked["scope"] == "combinational" and checked["arrivals"] == 16
                    and checked["paths"] == baseline["pin_pairs"], f"{key}: incomplete paths")
            routes[key] = dict(stock_ps=baseline["critical"]["total_ps"],
                               fresh_ps=checked["ceil_ps"], paths=checked["paths"],
                               endpoints=checked["arrivals"], asc=digest(work / "test.asc"))
    return routes


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "icestorm", "patched", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    routes = compare_routes(args.build.resolve(), args.icestorm, args.patched.resolve(), args.out)
    report = dict(patched=digest(args.patched), routes=routes)
    (args.out / "automatic.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        recorded = json.loads((HERE / "automatic.json").read_bytes())
        if report["patched"] != recorded["patched"]:
            print("Different nextpnr binary, comparing all routes")
        require(routes == recorded["routes"], "different automatic placement results")
    for key, row in routes.items():
        print(key, row["stock_ps"], row["fresh_ps"], 20000 - row["fresh_ps"], "ps")


if __name__ == "__main__":
    main()
