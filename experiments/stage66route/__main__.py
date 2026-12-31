"""Run three real layouts and four physical negative controls on the same 64e mapping."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project.manifest import digest
from . import HERE, PCF, PERIODS, SEEDS, prepare, route
from .audit import CLOCK_NET, RESOURCES, fixture, hardware, measure, mismatches


def portable(path):
    # Preserve actual files. Only cross-checks omit the absolute Yosys install prefix.
    prefix = Path(shutil.which("yosys")).resolve().parent / "../share/yosys"
    raw = path.read_bytes()
    for root in (prefix, prefix.resolve()):
        raw = raw.replace(str(root).encode() + b"/", b"@YOSYS@/")
    return sha256(raw).hexdigest()


def inspect(out, sites, periods=PERIODS):
    top = decode((out / "routed.json").read_bytes())["modules"]["top"]
    report = decode((out / "report.json").read_bytes())
    site = hardware(top, report)
    require(not mismatches(top, sites), "different physical pins")
    paths = measure(top, report, (out / "route.log").read_text(), periods)
    require("\n.device 1k\n" in (out / "design.asc").read_text()
            and '(CELLTYPE "ICESTORM_RAM")' in (out / "design.sdf").read_text()
            and report["detailed_net_timings"], "missing physical results")
    return dict(ram=site, paths=paths,
                files={name: digest(out / name) for name in ("design.asc", "design.sdf", "design.sdc", "design.pcf")}
                      | {f"{name}@YOSYS": portable(out / name) for name in ("routed.json", "report.json")})


def rejected(out, sites, reason):
    try:
        inspect(out, sites)
    except ValueError as error:
        require(str(error) == reason, error)
    else:
        raise ValueError(f"{out.name} escaped: {reason}")


def controls(work, sites):
    seed = SEEDS[0]
    failures = {}
    for case, periods, name, expected in (
        ("swapped", dict(tx_clk=20, rx_clk=10), "tx_clk", dict(tx_clk=50, rx_clk=100)),
        ("missing", dict(tx_clk=10), "rx_clk", dict(tx_clk=100, rx_clk=12)),
    ):
        out = route(work, case, seed, periods)
        rejected(out, sites, "wrong primary period: " + name)
        report = decode((out / "report.json").read_bytes())
        observed = {k: report["fmax"][net]["constraint"] for k, net in CLOCK_NET.items()}
        require(observed == expected, "unexpected active constraints")
        failures[case] = observed
    pcf = PCF.read_text().replace("address[0] 42", "address[0] 80").replace("address[1] 80", "address[1] 42")
    out = route(work, "swapped-pins", seed, pcf=pcf)
    rejected(out, sites, "different physical pins")
    pins = mismatches(decode((out / "routed.json").read_bytes())["modules"]["top"], sites)
    require(pins == ["address[0]", "address[1]"], "missing pin fault")
    tight = dict(tx_clk=1, rx_clk=20)
    out = route(work, "violated", seed, tight, code=1)
    paths = inspect(out, sites, tight)["paths"]
    require(paths["tx_clk"]["slack_ps"] < 0 < paths["rx_clk"]["slack_ps"]
            and "ERROR: Max frequency for clock 'tx_clk$" in (out / "route.log").read_text(),
            "expected actual transmit clock violation")
    return dict(wrong_mhz=failures, wrong_pins=pins, violated=paths)


def rebuild(work, compiler):
    artifacts = prepare(work, compiler)
    share = Path(os.environ["XUMI_ICE_ROOT"]) / "share"
    chipdb = share / "fpga-icestorm/chipdb/chipdb-1k.txt"
    version = subprocess.check_output(["nextpnr-ice40", "--version"], stderr=subprocess.STDOUT, text=True).strip()
    require("(Version 0.9-3)" in version, version)
    tools = dict(version=version, chipdb=digest(share / "nextpnr/ice40/chipdb-1k.bin"),
                 pin_db=digest(chipdb), nextpnr=digest(shutil.which("nextpnr-ice40")))
    sites = fixture(chipdb)
    designs = {}
    for seed in SEEDS:
        name = f"seed{seed}"
        out = route(work, name, seed)
        design = inspect(out, sites)
        require(all(p["slack_ps"] >= 0 for p in design["paths"].values()), "unmet clock target")
        designs[name] = design
    require(len({r["files"]["design.asc"] for r in designs.values()}) == len(SEEDS), "repeated layout")
    faults = controls(work, sites)
    # Local provenance includes unmodified inputs, outputs and nondeterministic logs.
    receipt = {str(f.relative_to(work)): digest(f) for f in work.rglob("*") if f.is_file()}
    (work / "receipt.json").write_text(json.dumps(dict(compiler=digest(compiler), files=receipt),
                                                  indent=2, sort_keys=True) + "\n")
    return dict(periods_ns=PERIODS, resources=RESOURCES, tools=tools, mapping=artifacts,
                timing=digest(work / "timing.json"), seeds=designs, controls=faults)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, help="empty output directory, otherwise use a temporary directory")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-66route-") as tmp:
        result = rebuild(args.out or Path(tmp), args.compiler)
    summary = json.dumps(result, sort_keys=True, indent=2)
    if args.out:
        (args.out / "results.json").write_text(summary + "\n")
    if args.compare:
        require(result == decode((HERE / "results.json").read_bytes()), "layout archive differs")
    print(summary)


if __name__ == "__main__":
    main()
