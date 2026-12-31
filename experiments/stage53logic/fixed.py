"""Separate paired placement study. Freeze only LC sites from the seed 41 archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import COUNT, HERE
from .__main__ import SELECTED, load, route, synth
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage52pipe.check import timing
from ..stage53place.build import registers
from ..stage53place.replay import packed
from ..syntax.verify_rtl import run

HOOK = HERE.parent/"stage53place/place.py"
SEEDS = range(71, 76)


def sites(work):
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    return {n: c["attributes"]["NEXTPNR_BEL"] for n, c in cells.items() if c["type"] == "ICESTORM_LC"}


def trial(work, key, exe, share, model, reference, reports):
    temp = SELECTED[key]
    op = "umul" if key.split("/")[1] == "1" else "smul"
    cells, proof = synth(work, key, exe)
    design = json.loads((work/"net.json").read_bytes())["modules"]["Product"]
    require(registers(design) == cells == reference["cells"] and proof == reference["proofs"]
            and digest(work/"net.v") == reference["mapped"] and digest(work/"dut.il") == reference["source"],
            "different mapped circuit")
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    first, report = route(work, prefix, 41, temp)
    nominal = "default" if temp is None else "seed41"
    require(first == reference["runs"][nominal] and report == reports[nominal], "changed launch placement")
    origin = sites(work)
    (work/"sites.json").write_text(json.dumps(origin, sort_keys=True))
    shutil.copyfile(HOOK, work/"place.py")
    rows, records, simulations = {}, {}, {}
    for seed in SEEDS:
        for kind in ("free", "fixed"):
            label = f"{kind}/{seed}"
            row, record = route(work, prefix, seed, temp, fixed=kind == "fixed")
            record["sites"] = sites(work)
            require(kind == "free" or record["sites"] == origin, "fixed site mismatch")
            run(work, "yosys", "-qp", "read_json routed.json; rename top Product; write_verilog -noattr routed.v")
            row["packed"] = h = digest(work/"routed.v")
            if h not in simulations:
                simulations[h] = packed(work, model, op)
            rows[label] = row
            records[label] = record
            print(key, label, row["achieved_mhz"], row["status"], flush=True)
    return dict(origin=origin, runs=rows, packed=simulations), records


def verify(results, records):
    ref = load()[0]["cases"]
    require(results["inputs"] == inputs(), "stale floorplan inputs")
    require(set(results["cases"]) == set(records) == set(SELECTED), "unpaired configurations")
    for key, case in results["cases"].items():
        op = "umul" if key.split("/")[1] == "1" else "smul"
        runs, origin = case["runs"], case["origin"]
        require(len(set(origin.values())) == len(origin), "duplicate binding")
        require(set(runs) == set(records[key]) == {f"{k}/{i}" for i in SEEDS for k in ("free", "fixed")},
                "missing seeds")
        require(set(case["packed"]) == {r["packed"] for r in runs.values()}, "missing simulation")
        for label, row in runs.items():
            kind, seed = label.split("/")
            report = records[key][label]
            stats = timing(report, 32, {})
            require({k: row[k] for k in stats} == stats and row["exit_code"] == int(stats["slack_ps"] < 0),
                    "timing or status mismatch")
            require(row["seed"] == int(seed) and row["starttemp"] == SELECTED[key], "placer settings changed")
            require(set(origin) == set(report["sites"]) and len(origin) == row["used"]["ICESTORM_LC"]
                    and len(origin) == len(set(report["sites"].values())), "incomplete site set")
            require(kind == "free" or origin == report["sites"], "placement mismatch")
            if kind == "fixed":
                require(row["exit_code"] == 0, "fixed placement failed timing")
            used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
            require(used == row["used"] and used["SB_IO"] == 34, "resource mismatch")
            sim = case["packed"][row["packed"]]
            require(sim["op"] == op and sim["vectors"] == ref[key]["vectors"] and sim["verilog_2005"] == COUNT
                    and sim["systemverilog_2012_first_error"] == "after edge 1 expected=0000 result=xxxx",
                    "incorrect packed replay")


def inputs():
    return {p.name: digest(p) for p in (HOOK, HERE/"results.json", HERE/"reports.json.gz")}


def archive():
    results = json.loads((HERE/"fixed.json").read_bytes())
    records = json.loads(gzip.decompress((HERE/"fixed.json.gz").read_bytes()))
    verify(results, records)
    return results, records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    model = Path(shutil.which("yosys")).resolve().parents[1]/"share/yosys/ice40/cells_sim.v"
    data, reports = load()
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp")}
    tools.update(chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"), model=digest(model))
    require(dict(tools, xumi=data["tools"]["xumi"]) == data["tools"], "unverified tool or model")

    def worker(key):
        with TemporaryDirectory() as tmp:
            return trial(Path(tmp), key, exe, share, model, data["cases"][key], reports[key])

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows, observations = zip(*pool.map(worker, SELECTED))
    results = dict(inputs=inputs(), compiler=digest(exe), cases=dict(zip(SELECTED, rows)))
    records = dict(zip(SELECTED, observations))
    verify(results, records)
    if args.out:
        args.out.mkdir(parents=True)
        (args.out/"fixed.json").write_text(json.dumps(results, sort_keys=True, indent=2)+"\n")
        raw = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
        (args.out/"fixed.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    else:
        old, evidence = archive()
        require(results == dict(old, compiler=digest(exe)) and records == evidence, "changed fixed placement")


if __name__ == "__main__":
    main()
