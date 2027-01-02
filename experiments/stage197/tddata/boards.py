"""Recreate the frozen YADAN controls with a post-bitgen placement report."""
import argparse
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import HERE, STRATEGIES, execute
from ..td.reports import phases, inspect, require

PILOT = ("yadan_blink/default-1", "yadan_monitor/default-1")
OTHERS = tuple(f"{design}/default-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
               for seed in (1, 7, 41) if design == "hand_blink" or seed != 1) + tuple(
                   f"yadan_monitor/{mode}-1" for mode in ("area", "runtime", "timing"))
RESERVE = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                for mode in ("area", "runtime", "timing") for seed in (1,7,41)
                if design != "yadan_monitor" or seed != 1)
FRESH = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
              for mode in ("area", "runtime", "timing") for seed in (2,3))
SERIAL = tuple(f"yadan_monitor/{mode}-{seed}" for mode in STRATEGIES for seed in (4,5,6,8,9,10))
SWITCHES = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                 for mode in STRATEGIES for seed in (11, 12, 13))
SELECTORS = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                  for mode in STRATEGIES for seed in (14, 15))
BOUNDARY = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                 for mode in STRATEGIES for seed in (16, 17))
ROUTING = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                for mode in STRATEGIES for seed in (18, 19))
OWNERSHIP = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                  for mode in STRATEGIES for seed in (20, 21))
SPECIAL = tuple(f"{design}/{mode}-{seed}" for design in ("hand_blink", "yadan_blink", "yadan_monitor")
                for mode in STRATEGIES for seed in (22, 23))


def collect(args, name):
    design, strategy = name.split("/")
    strategy, seed = strategy.split("-")
    historical = name in PILOT + OTHERS + RESERVE
    source_seed = seed if historical else "1"
    reference = args.history/design/(strategy+"-"+source_seed)
    source = reference/"inputs"
    syn, phy = STRATEGIES[strategy]
    case = dict(design=design, top="yadan_monitor" if design == "yadan_monitor" else "yadan_blink",
                device="EG4S20NG88", grade="NA", seed=int(seed), syn=syn, phy=phy, strategy=strategy)
    record = json.loads((reference/"sample.json").read_bytes())
    require(record["status"] == "collected" and
            (case | {"seed":int(source_seed)}).items() <= record["case"].items(), "archive identity")
    if design != "hand_blink":
        require(record["case"]["xumi_revision"] ==
                "4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e", "exporter")
    pins = {p["name"]: (p["direction"], p["pin"], p["standard"]) for p in record["io"]}
    flow = (HERE/"flow.tcl").read_text()
    require((source/"flow.tcl").read_text() == flow, "different archived flow")
    root = args.out/name
    work = root/"td"
    work.mkdir(parents=True)
    save_report(root/"flow.tcl", flow + "\nwrite_pnl design.pnl -cro -v\n")
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", root/"flow.tcl", "/work/flow.tcl"]
    for ext in ("v", "sdc", "adc"):
        mounts.extend(["--ro-bind", source/("top."+ext), "/work/top."+ext])
    for key in ("grade", "seed", "syn", "phy", "top"):
        mounts.extend(["--setenv", "MODEL" if key == "top" else key.upper(), str(case[key])])
    sample = dict(case=case, steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 180_000_000_000)
    print(name, "TD exit", code, flush=True)
    require(code == 0, "TD rerun")
    phases(work, sample)
    inspect(work, sample, pins, (root/"td.log").read_text(errors="replace"))
    require((work/"design.pnl").stat().st_size > 0, "PNL")
    same = ("build", "gate_sync_cells", "io")
    if historical:
        same += ("resources", "route_input", "sta")
    for key in same:
        require(sample[key] == record[key], "changed "+key)
    save_report(root/"sample.json", json.dumps(sample, indent=2)+"\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "history", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    groups = dict(pilot=PILOT, others=OTHERS, reserve=RESERVE, fresh=FRESH, serial=SERIAL,
                  switches=SWITCHES, selectors=SELECTORS, boundary=BOUNDARY, routing=ROUTING,
                  ownership=OWNERSHIP, special=SPECIAL)
    cli.add_argument("--group", required=True, choices=groups)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir, args.history)):
        cli.error("keep outputs apart from TD and historical records")
    os.umask(0o077)
    args.out.mkdir()
    for name in groups[args.group]:
        collect(args, name)


if __name__ == "__main__":
    main()
