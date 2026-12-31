"""Place a registered 8-bit UP5K product and audit internal setup on a stock route."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from xumi_tools.coverage import require, unique
from . import prepare
from .timing import DATABASE, POLICY, check


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load(target):
    cfg = tomllib.loads(target.decode())
    device = {k: POLICY[k] for k in ("device", "package", "timing_sha256")}
    if cfg["format"] == "product-placement-v1":
        fields = {"format", "period_ps", "top", "clock", "reset", "operands", "result"}
        require(set(cfg) in (fields, fields | {"placement"}), "unexpected project fields")
        if "placement" in cfg:
            places = cfg["placement"]
            require(set(places) == {"inputs", "outputs", "dsp"}
                    and all(isinstance(places[k], list) and len(places[k]) == 16
                            for k in ("inputs", "outputs")), "expected 32 register sites and a DSP site")
            sites = places["inputs"] + places["outputs"] + [places["dsp"]]
            require(all(isinstance(s, str) and s for s in sites) and len(set(sites)) == 33,
                    "invalid or overlapping sites")
            cfg["placement"] = sites
        cfg.update(device)
    else:
        # Phase 53 projects also pinned the device and database in the project.
        require(cfg["format"] == "iceproduct-v1" and all(cfg.get(k) == v for k,v in device.items()),
                "unsupported target or timing library")
    require(type(cfg["period_ps"]) is int and cfg["period_ps"] > 0, "invalid period")
    return cfg


def check_period(period_ps, signed):
    # UltraPlus DS-02008-2.4, Table 4.17. A short modeled path does not
    # qualify signed bypass operation above the specified 50 MHz ceiling.
    if signed:
        limit = POLICY["signed_bypass_max_mhz"]
        require(type(limit) is int and limit > 0, "invalid signed bypass frequency")
        require(period_ps * limit >= 1_000_000,
                f"signed UP5K bypass is limited to {limit} MHz (DS-02008 Table 4.17)")


def run(work, netlist, target, layout, seed):
    cfg = load(target)
    net, expected = prepare(json.loads(netlist, object_pairs_hook=unique), cfg, layout)
    check_period(cfg["period_ps"], signed=expected[0])
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    library = (share/POLICY["timing_file"]).read_bytes()
    require(sha256(library).hexdigest() == DATABASE, "unexpected timing database")
    tool = shutil.which("nextpnr-ice40")
    require(tool, "nextpnr-ice40 not found")
    tool = Path(tool).resolve()
    snapshot = digest(tool)
    work = work.resolve()
    work.mkdir(parents=True)
    # Preserve the original ordering. Changing cell order can perturb placement.
    (work/"net.json").write_bytes(netlist if layout == "auto" else json.dumps(net).encode())
    args = ["--"+cfg["device"], "--package", cfg["package"], "--seed", str(seed),
            "--freq", str(1e6/cfg["period_ps"]), "--json", "net.json", "--write", "routed.json",
            "--asc", "test.asc", "--report", "report.json", "--sdf", "timing.sdf",
            "--detailed-timing-report"]
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    proc = subprocess.run([*prefix, tool, *args], cwd=work, capture_output=True, timeout=90)
    (work/"route.log").write_bytes(proc.stdout + proc.stderr)
    require(proc.returncode == 0 and digest(tool) == snapshot, "route failed or binary changed")
    route = json.loads((work/"routed.json").read_bytes(), object_pairs_hook=unique)
    raw = json.loads((work/"report.json").read_bytes(), object_pairs_hook=unique)
    require(raw["fmax"] == {} and raw["utilization"]["ICESTORM_DSP"]["used"] == 1,
            "expected stock router with one uncovered DSP")
    result, paths = check(route["modules"]["top"], (work/"timing.sdf").read_text(), library,
                          cfg, layout, expected)
    (work/"paths.json").write_text(json.dumps(paths, sort_keys=True, indent=2)+"\n")
    products = ["net.json", "routed.json", "test.asc", "report.json", "timing.sdf", "paths.json"]
    result.update(layout=layout, seed=seed, native_fmax=raw["fmax"], period_ps=cfg["period_ps"],
                  nextpnr=snapshot, database=DATABASE, target=sha256(target).hexdigest(),
                  input=sha256(netlist).hexdigest(), products={p: digest(work/p) for p in products})
    (work/"setup.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("netlist", type=Path, help="Yosys synth_ice40 -device u -dsp JSON")
    cli.add_argument("--target", type=Path, required=True)
    cli.add_argument("--layout", choices=("auto", "cluster", "dual"), required=True)
    cli.add_argument("--seed", type=int, default=41)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--check", action="store_true", help="rebuild and compare an existing delivery")
    cfg = cli.parse_args()
    try:
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"run" if cfg.check else cfg.out
            result = run(out, cfg.netlist.read_bytes(), cfg.target.read_bytes(), cfg.layout, cfg.seed)
            if cfg.check:
                for file in [*result["products"], "setup.json"]:
                    require((out/file).read_bytes() == (cfg.out/file).read_bytes(), f"changed {file}")
        print(json.dumps(result, sort_keys=True, indent=2))
    except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"E_ICEPRODUCT: {exc}", file=sys.stderr)
        return 2
    return int(result["status"] != "met")


if __name__ == "__main__":
    sys.exit(main())
