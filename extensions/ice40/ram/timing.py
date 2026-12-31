"""Route a single HX1K 256x16 read_old design and audit timing coverage."""
import argparse
from decimal import Decimal
from fractions import Fraction
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.extensions import resolve
from xumi_tools.ir import hierarchy
from xumi_tools.mapping.__main__ import build, compare, compile_design, executable, require
from xumi_tools.project.manifest import digest, encoded

PACKAGE = Path(__file__).resolve().parent
if __package__:
    from . import arcs, audit, paths
else:
    sys.path.insert(0, str(PACKAGE))
    import arcs
    import audit
    import paths

FILES = {
    "nextpnr/ice40/chipdb-1k.bin": "aa02964924bf24738564c50f56b1aaa2aaf68c29cd04cb7328eaf911f1a981d1",
    "fpga-icestorm/chipdb/chipdb-1k.txt": "45fc87943a5dbf5ef1f0d7e38ccb30214a9946073367cfb39eb7e547a2aaf073",
    "fpga-icestorm/chipdb/timings_hx1k.txt": arcs.DATABASE,
}


def intent(ir, timing):
    """Accept only primary rising clocks and budgets tied to the declared domain."""
    name, definitions = hierarchy(ir)
    top = definitions[name]
    require(timing["module"] == name and timing["sta"] == "not_run"
            and not any(timing[key] for key in ("unconstrained_clocks", "unconstrained_io",
                                               "exceptions", "requirements")),
            "incomplete or unsupported timing constraints")
    for unit in definitions.values():
        require(not unit["latch"] and all(d["edge"] == "rising" and
                (not d["reset"] or d["reset"]["mode"] == "sync") for d in unit["domains"].values()),
                "expected rising edges and synchronous resets")
    ram, = top["memories"].values()
    require((ram["kind"], ram["width"], ram["depth"], ram["read"]["mode"]) ==
            ("ram", 16, 256, "read_old"), "expected one top-level 256x16 read_old RAM")
    domains = top["domains"]
    periods, budgets, ports = {}, {}, {}
    for c in sorted(timing["clocks"], key=lambda c: (c["declared_at"]["line"], c["declared_at"]["column"])):
        clock = c["port"]
        ps = Fraction(c["period_ns"]) * 1000
        require(clock not in periods and c["direction"] == "input" and c["default_waveform"]
                and c["rise_ns"] == "0" and ps.denominator == 1 and ps > 0
                and ps * Fraction(c["frequency_hz"]) == 10**12, f"unsupported clock {clock}")
        periods[clock] = int(ps)
    require(periods and set(periods) == {d["clock"] for d in domains.values()}, "wrong primary clocks")
    rows = {row["port"]: row for row in timing["io_budgets"]}
    require(len(rows) == len(timing["io_budgets"]), "duplicate budgets")
    for name, signal in top["signals"].items():
        direction, width = signal["role"], signal["width"]
        if direction not in ("input", "output"):
            continue
        require(re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", name), f"unsupported port {name}")
        ports[name] = dict(direction=direction, width=width)
        if signal["port_role"] == "clock":
            require(name in periods and width == 1 and direction == "input", f"invalid clock {name}")
            continue
        require(name in rows, f"missing budget for {name}")
        row = rows.pop(name)
        reset = signal["port_role"] == "reset"
        if reset:
            domain, = [d for d in domains.values() if d["reset"] and d["reset"]["signal"] == name]
            require(row.get("active_high") == domain["reset"]["active_high"], f"wrong reset {name}")
        else:
            domain = domains[signal["domain"]]
        require(row["clock"] == domain["clock"] and row["edge"] == "rising"
                and row["direction"] == direction and row["width"] == width
                and row.get("reset", False) == reset, f"budget disagrees with declared domain or port {name}")
        for i in range(width):
            bit = name if width == 1 else f"{name}[{i}]"
            budgets[bit] = dict(clock=row["clock"], direction=direction, reset=reset,
                                min_ps=str(Fraction(row["min_ns"]) * 1000),
                                max_ps=str(Fraction(row["max_ns"]) * 1000))
    require(not rows, "extraneous budgets")
    return dict(periods=periods, ram_clock=domains[ram["domain"]]["clock"], ports=ports, budgets=budgets)


def check_pcf(text, pin_table, spec):
    rows = pin_table.split("\n.pins tq144\n", 1)[1].split("\n.", 1)[0]
    bels = {n: f"X{x}/Y{y}/io{i}" for n, x, y, i in
            (line.split() for line in rows.splitlines() if line.strip())}
    pins, used = {}, set()
    for line in text.splitlines():
        fields = line.partition("#")[0].split()
        if not fields:
            continue
        require(len(fields) == 3 and fields[0] == "set_io", "expected set_io PORT PIN")
        _, name, pin = fields
        require(name not in pins and pin in bels and pin not in used, f"invalid or duplicate pin {line}")
        pins[name] = dict(pin=pin, bel=bels[pin])
        used.add(pin)
    require(set(pins) == spec["periods"].keys() | spec["budgets"].keys(), "PCF port set mismatch")
    return pins


def check_ports(module, pins, spec):
    ios = [c for c in module["cells"].values() if c["type"] == "SB_IO"]
    loc = {c["connections"]["PACKAGE_PIN"][0]: c["attributes"]["NEXTPNR_BEL"] for c in ios}
    require(len(loc) == len(ios) == len(pins) and module["ports"].keys() == spec["ports"].keys(),
            "changed port set")
    for name, port in module["ports"].items():
        width = len(port["bits"])
        require(spec["ports"][name] == dict(direction=port["direction"], width=width),
                f"changed port {name}")
        for i, net in enumerate(port["bits"]):
            bit = name if width == 1 else f"{name}[{i}]"
            require(loc.pop(net, None) == pins[bit]["bel"], f"placement mismatch at {bit}")


def route(work, seed, share, periods, tool):
    (work/"design.sdc").write_text("".join(
        f"create_clock -period {Decimal(ps)/1000} [get_ports {name}]\n" for name, ps in periods.items()))
    cmd = [tool, "--hx1k", "--package", "tq144", "--seed", str(seed),
           "--json", "mapped.json", "--pcf", "design.pcf", "--sdc", "design.sdc",
           "--report", "report.json", "--write", "routed.json", "--sdf", "design.sdf",
           "--asc", "design.asc", "--detailed-timing-report"]
    if share != Path("/usr/share"):
        cmd = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
               "--ro-bind", share, "/usr/share", *cmd]
    proc = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=240)
    bad = [s for s in proc.stdout.splitlines() if s.startswith(("ERROR:", "Warning:", "WARNING:"))]
    require(proc.returncode in (0, 1) and all(s.startswith("ERROR: Max frequency for clock '")
            and "(FAIL at " in s for s in bad), "routing failed: " + str(bad or proc.stdout[-500:]))
    report = json.loads((work/"report.json").read_bytes())
    clocks = report["fmax"]
    expected = {name+"$SB_IO_IN_$glb_clk": 10**6/ps for name, ps in periods.items()}
    require(clocks.keys() == expected.keys() and all(
        math.isclose(clocks[name]["constraint"], mhz, rel_tol=1e-6) for name, mhz in expected.items()),
        "nextpnr clock mismatch")
    failed = sorted(name for name, c in clocks.items() if c["achieved"] < c["constraint"])
    require(proc.returncode == int(bool(failed)) and len(failed) == len(bad)
            and all(any(f"'{clock}'" in s for s in bad) for clock in failed),
            "inconsistent timing failure")
    return report, failed
def check_io(rows, budgets):
    # A correct domain on the external port alone cannot rule out a path
    # to a different clock inside the placed design.
    seen = set()
    for row in rows:
        for direction, clock in (("input", "capture"), ("output", "launch")):
            port = row[direction+"_port"]
            if port is None:
                continue
            require(port in budgets and budgets[port]["direction"] == direction,
                    f"unexpected I/O path {port}")
            require(budgets[port]["clock"] == row[clock],
                    f"unmodeled I/O clock path {port}: {row['start']} -> {row['end']}")
            seen.add(port)
    require(seen == budgets.keys(), "budget without physical path")


def analyze(args, work, mapping_dir):
    share = args.share.resolve(strict=True)
    tool = executable("nextpnr-ice40")
    inputs = {share/name: value for name, value in FILES.items()}
    inputs.update({tool: digest(tool), args.pcf: digest(args.pcf)})
    require(all(digest(p) == v for p, v in inputs.items()), "unverified HX1K device data")
    lock = resolve([PACKAGE], base=PACKAGE).lock()
    mapped = build(args, mapping_dir)
    req = dict(mapped["request"], timing=args.timing, emit=["timing", "netmap", "rtlil", "ir", "sources"])
    compiler = executable(args.compiler)
    art = compile_design(compiler, req)
    require(art["rtlil"] == (mapping_dir/"design.il").read_text()
            and all(encoded(art[k]) == (mapping_dir/f"{k}.json").read_bytes() for k in ("ir", "sources"))
            and art["timing"] == art["netmap"]["timing"], "design changed with timing constraints")
    spec = intent(art["ir"], art["timing"])
    inputs[compiler] = mapped["tools"]["compiler"]
    inputs.update({Path(row["path"]): row["sha256"] for row in art["sources"]["files"]})
    inputs.update({Path(row["file"]): row["sha256"] for row in art["netmap"]["timing_files"]})
    inputs.update({Path(req["images"][name]): sha for name, sha in mapped["image_sha256"].items()})
    shutil.copyfile(args.pcf, work/"design.pcf")
    table = share/"fpga-icestorm/chipdb/chipdb-1k.txt"
    pins = check_pcf((work/"design.pcf").read_text(), table.read_text(), spec)
    shutil.copyfile(mapping_dir/"mapped.json", work/"mapped.json")
    net = json.loads((work/"mapped.json").read_bytes())["modules"][mapped["top"]]
    block = audit.inspect(net)
    require(net["cells"][block["instance"]]["connections"]["RCLK"] == net["ports"][spec["ram_clock"]]["bits"],
            "mapped RAM clock mismatch")
    report, failed = route(work, args.seed, share, spec["periods"], tool)
    module = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    check_ports(module, pins, spec)
    sdf = (work/"design.sdf").read_text()
    model = arcs.verify(module, sdf, share/"fpga-icestorm/chipdb/timings_hx1k.txt")
    result = paths.analyze(module, sdf, spec["periods"], model)
    verified = paths.verify_report(result, report)
    for pin in arcs.CLOCKS:
        require(result["clocks"][model["instance"]+"/"+pin]["clock"] == spec["ram_clock"],
                f"routed RAM clock mismatch at {pin}")
    # I/O constraints are retained for traceability. The pad and clock models
    # are insufficient for asserting a board-level arrival time or slack.
    check_io(result["paths"], spec["budgets"])
    summary = result["summary"]
    negative = sum(c["negative"] for c in summary["per_clock"].values())
    for name, data in (("mapping", mapped), ("timing", art["timing"]), ("arcs", model), ("paths", result)):
        (work/f"{name}.json").write_bytes(encoded(data))
    require(all(digest(p) == v for p, v in inputs.items())
            and digest(work/"design.pcf") == inputs[args.pcf]
            and resolve([PACKAGE], base=PACKAGE).lock() == lock, "timing input changed")
    status = "violated" if failed or negative else "incomplete"
    coverage = dict(format="ice40-ram-coverage-v1", status=status, top=mapped["top"], seed=args.seed,
                    target=mapped["target"], package="tq144", extension=lock, models=FILES,
                    nextpnr_sha256=inputs[tool], failed_clocks=failed, negative_estimates=negative,
                    spec=spec, pins=pins, timing_files=art["netmap"]["timing_files"],
                    fmax=report["fmax"], checked=verified, summary=summary, ram=model["sdf"],
                    gaps=["min_delay", "clock_skew", "io_pad", "cross_domain", "control_pin_model"],
                    sta="not_signed_off", functional_replay="not_run",
                    artifacts={p.name: digest(p) for p in work.iterdir()})
    (work/"coverage.json").write_bytes(encoded(coverage))
    return coverage


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source")
    cli.add_argument("--compiler", default="target/release/xumi")
    for flag in ("lib", "library", "image", "timing"):
        cli.add_argument("--"+flag, action="append", default=[])
    cli.add_argument("-P", dest="params", action="append", default=[])
    cli.add_argument("--share", type=Path, required=True, help="trusted IceStorm and nextpnr data root")
    cli.add_argument("--pcf", type=Path, required=True)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--check", action="store_true", help="rebuild and compare an existing delivery")
    args = cli.parse_args()
    args.target, args.require, args.replay = PACKAGE/"hx1k.toml", ["ram"], None
    try:
        require(0 < args.seed < 2**32, "expected a positive 32-bit seed")
        if not args.check:
            require(not args.out.exists() and not args.out.is_symlink(), "output already exists")
            args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=None if args.check else args.out.parent) as tmp:
            work, mapping = Path(tmp).resolve()/"route", Path(tmp)/"mapping"
            work.mkdir()
            mapping.mkdir()
            result = analyze(args, work, mapping)
            if args.check:
                compare(args.out, work)
            else:
                work.rename(args.out)
        print(json.dumps({k: result[k] for k in ("status", "seed", "failed_clocks", "negative_estimates")}))
        return 1 if result["status"] == "violated" else 3
    except (OSError, ValueError, IndexError, KeyError, TypeError, ArithmeticError,
            subprocess.TimeoutExpired) as error:
        print(f"E_RAM_TIMING: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
