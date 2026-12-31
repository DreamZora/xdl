"""Compare direct one-cycle Booth circuits and exact structural adder recovery."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1
from . import BASE, COUNT, HERE
from .replay import BENCH, interpreter, mapped
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage52pipe.__main__ import evidence
from ..stage52pipe.check import timing
from ..syntax.verify_rtl import run

EX = V1/"examples/stage53logic"
SOURCES = {k: EX/k/"Product.xdl" for k in ("folded", "explicit")}
FILES = dict(SOURCES, adder=HERE/"Ad.xum", bench=BENCH, baseline=BASE)
# Seed 41 was used in tuning. Keep the independent seeds out of that search.
SELECTED = {"folded/1/rtlil": 200, "explicit/2/rtlil": None,
            "folded/1/recover": 200, "explicit/2/recover": 100}
SEEDS = (41, *range(1, 11))
PLANS = [f"{k}/{m}/{fmt}" for k in SOURCES for m in (1, 2) for fmt in ("rtlil", "gates")]
PLANS += [k for k in SELECTED if k.endswith("recover")]
RECOVER = ("extract -map gates.il -constports -nodefaultswaps; select -assert-count 2 t:Add; "
           "techmap -map rtlil.il; select -assert-none t:Add; ")


def prove(work, exe):
    shutil.copyfile(FILES["adder"], work/"Ad.xum")
    for fmt in ("rtlil", "gates"):
        (work/f"{fmt}.il").write_text(run(work, exe, "Ad.xum", "--emit", fmt))
    run(work, "yosys", "-q", "-p", "read_rtlil gates.il; rename Add gates; read_rtlil rtlil.il; "
        "rename Add word; miter -equiv -flatten gates word m; hierarchy -check -top m; "
        "sat -verify -prove trigger 0 m")
    run(work, "yosys", "-q", "-p", "read_rtlil dut.il; design -save orig; "+RECOVER+
        "rename Product mapped; design -copy-from orig -as raw Product; equiv_make raw mapped equiv; "
        "hierarchy -check -top equiv; equiv_struct -icells; equiv_simple -short; equiv_status -assert")
    return {k: digest(work/f"{k}.il") for k in ("rtlil", "gates")}


def route(work, prefix, seed, temp, *, fixed=False):
    placer = [] if temp is None else ["--placer", "sa", "--starttemp", str(temp)]
    cmd = [*prefix, "nextpnr-ice40", "--up5k", "--package", "sg48", "--seed", str(seed),
           "--freq", "50", "--json", "net.json", "--asc", "test.asc", "--report", "report.json",
           "--detailed-timing-report", "--write", "routed.json", *placer]
    if fixed:
        cmd.extend(["--pre-place", "place.py"])
    for f in ("test.asc", "report.json", "routed.json"):
        (work/f).unlink(missing_ok=True)
    p = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
    require(p.returncode in (0, 1) and (work/"report.json").is_file(), p.stdout[-1024:])
    record = evidence(work)
    stats = timing(record, 32, {})
    expected = int(stats["status"] == "fail")
    require(p.returncode == expected and (not expected or "FAIL at 50.00 MHz" in p.stdout), "unexpected route status")
    used = {k: v["used"] for k, v in record["utilization"].items() if v["used"]}
    require(not used.get("ICESTORM_DSP") and not used.get("ICESTORM_RAM") and used["SB_IO"] == 34,
            "unexpected resource")
    stats.update(exit_code=p.returncode, seed=seed, starttemp=temp, used=used, asc=digest(work/"test.asc"))
    return stats, record


def locations(key):
    result = {"default": (41, None)}
    if key in SELECTED:
        for seed in SEEDS:
            if seed != 41 or SELECTED[key] is not None:
                result[f"seed{seed}"] = (seed, SELECTED[key])
    return result


def synth(work, key, exe):
    name, mode, kind = key.split("/")
    shutil.copyfile(SOURCES[name], work/"Product.xum")
    cmd = [exe, "Product.xum", "-P", f"MODE={mode}"]
    t = json.loads(run(work, *cmd, "--emit", "timing"))
    clk, = t["clocks"]
    require(clk["port"] == "clk" and clk["frequency_hz"] == "50000000" and
            not t["unconstrained_clocks"] and not t["exceptions"] and not t["io_budgets"] and
            t["unconstrained_io"] == ["rst", "a", "b", "result"], "changed budget")
    if kind == "rtlil":
        interpreter(work, cmd, int(mode))
    emit = "rtlil" if kind == "rtlil" else "gates"
    (work/"dut.il").write_text(run(work, *cmd, "--emit", emit))
    proofs = prove(work, exe) if kind == "recover" else {}
    option = "-dsp" if emit == "gates" else ""
    run(work, "yosys", "-q", "-p", "read_rtlil dut.il; "+(RECOVER if proofs else "")+
        f"synth_ice40 -device u -top Product {option}; check -assert; scc -expect 0; "
        "write_json net.json; write_verilog -noattr net.v")
    net = json.loads((work/"net.json").read_bytes())["modules"]["Product"]
    cells = Counter(c["type"] for c in net["cells"].values())
    require(cells["SB_DFFSR"] == 32 and set(cells) <= {"SB_DFFSR", "SB_CARRY", "SB_LUT4"}, "unexpected state")
    for c in net["cells"].values():
        if c["type"] == "SB_DFFSR":
            require(c["connections"]["C"] == net["ports"]["clk"]["bits"] and
                    c["connections"]["R"] == net["ports"]["rst"]["bits"], "clock or reset mismatch")
    return cells, proofs


def trial(work, key, exe, model, share):
    cells, proofs = synth(work, key, exe)
    vectors = mapped(work, model, int(key.split("/")[1]))
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    trials, records = {}, {}
    for label, (seed, temp) in locations(key).items():
        trials[label], records[label] = route(work, prefix, seed, temp)
    samples = [s for s in trials.values() if s["seed"] == 41]
    print(key, [s["achieved_mhz"] for s in samples], "independent",
          sum(s["exit_code"] == 0 for s in trials.values() if s["seed"] != 41), flush=True)
    return dict(cells=cells, samples=COUNT, vectors=vectors, source=digest(work/"dut.il"),
                mapped=digest(work/"net.v"), proofs=proofs, runs=trials), records


def load():
    return (json.loads((HERE/"results.json").read_bytes()),
            json.loads(gzip.decompress((HERE/"reports.json.gz").read_bytes())))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--jobs", type=int, default=5, choices=range(1, 11))
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    model = (opts.model or Path(shutil.which("yosys")).resolve().parents[1]/
             "share/yosys/ice40/cells_sim.v").resolve(strict=True)
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp")}
    tools.update(chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"), model=digest(model), xumi=digest(exe))
    known = json.loads(BASE.read_bytes())["tools"]
    require(all(known[k] == v for k, v in tools.items() if k != "xumi"), "unverified tools or model")
    sources = {k: digest(p) for k, p in FILES.items()}

    def worker(key):
        with TemporaryDirectory(prefix="xumi-53logic-") as tmp:
            return trial(Path(tmp), key, exe, model, share)

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        rows, reports = zip(*pool.map(worker, PLANS))
    require(sources == {k: digest(p) for k, p in FILES.items()} and digest(exe) == tools["xumi"], "changed inputs")
    data = dict(tools=tools, inputs=sources, cases=dict(zip(PLANS, rows)))
    records = dict(zip(PLANS, reports))
    for k, temp in SELECTED.items():
        runs = data["cases"][k]["runs"]
        require(runs["default" if temp is None else "seed41"]["exit_code"] == 0, "failed selected placement")
    if opts.out:
        opts.out.mkdir(parents=True)
        (opts.out/"results.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
        raw = json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
        (opts.out/"reports.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    else:
        prior, reports = load()
        prior["tools"]["xumi"] = tools["xumi"]
        require(prior == data and records == reports, "changed results")


if __name__ == "__main__":
    main()
