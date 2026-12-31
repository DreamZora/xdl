"""UP5K registered product. Functional and internal timing checks are separate."""
import argparse
import json
import os
import shutil
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage46h.device import vectors
from ..syntax.verify_rtl import run

HERE = Path(__file__).resolve().parent
CLOCK = "clk$SB_IO_IN_$glb_clk"
EDGE = "posedge " + CLOCK


def timing(report, hard):
    source, sink, reset, timed = set(), set(), set(), set()
    for line in report["detailed_net_timings"]:
        for pin in line["endpoints"]:
            launch, capture = line["event"], pin["event"]
            if launch == capture == EDGE:
                timed.add((pin["cell"], pin["port"]))
            elif launch == EDGE and capture == "<async>":
                sink.add(line["driver"])
            elif capture == EDGE and launch == "<async>":
                (reset if pin["port"] == "SR" else source).add(pin["cell"])
            else:
                raise ValueError("unexpected clock")
    require(len(source) == len(sink) == 16 and len(reset) == 32 and source | sink == reset,
            "missing input, output or reset endpoint")
    covered = {cell for cell, _ in timed}
    stats = dict(input_registers=len(source), output_registers=len(sink),
                 timed_output_registers=len(covered), timed_pins=len(timed))
    paths = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == EDGE]
    freq = report["fmax"]
    if hard and not freq:
        require(not timed and not paths, "partial timing report")
        return dict(stats, status="uncovered")
    require(covered == sink and set(freq) == {CLOCK} and freq[CLOCK]["constraint"] == 50,
            "incomplete timing")
    path, = paths
    start, end = path[0]["from"]["cell"], path[-1]["to"]["cell"]
    require(start in source and end in sink, "unexpected critical path")
    delay = sum(round(s["delay"]*1000) for s in path)
    mhz = freq[CLOCK]["achieved"]
    require(abs(delay - 1e6/mhz) < 1, "path sum mismatch")
    return dict(stats, status="pass" if delay <= 20000 else "fail", start=start, end=end,
                delay_ps=delay, slack_ps=20000-delay, achieved_mhz=round(mhz, 5))


def trial(work, exe, model, share, op, fmt, dsp):
    src = (HERE/"Product.xum").read_text().replace("umul(", op+"(")
    (work/"Product.xum").write_text(src)
    t = json.loads(run(work, exe, "Product.xum", "--emit", "timing"))
    clock, = t["clocks"]
    require(clock["port"] == "clk" and clock["frequency_hz"] == "50000000" and
            not t["unconstrained_clocks"] and t["unconstrained_io"] == ["rst", "a", "b", "result"],
            "timing inputs changed")
    (work/"dut.il").write_text(run(work, exe, "Product.xum", "--emit", fmt))
    option = "-dsp" if dsp else ""
    run(work, "yosys", "-q", "-p", "read_rtlil dut.il; synth_ice40 -device u -top Product "+option+
        "; check -assert; scc -expect 0; write_json net.json; write_verilog -noattr net.v")
    net = json.loads((work/"net.json").read_bytes())["modules"]["Product"]
    cells = Counter(c["type"] for c in net["cells"].values())
    hard = fmt == "rtlil" and dsp
    require(cells["SB_DFFSR"] == 32 and cells["SB_MAC16"] == int(hard), "mapping changed")
    for c in net["cells"].values():
        if c["type"] == "SB_DFFSR":
            require(c["connections"]["C"] == net["ports"]["clk"]["bits"], "wrong clock")
    (work/"expected.hex").write_text(vectors(op == "smul"))
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", model, HERE/"bench.sv", "net.v")
    require(run(work, "vvp", "sim", timeout=60).strip() == "PASS 65536", "partial replay")
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    run(work, *prefix, "nextpnr-ice40", "--up5k", "--package", "sg48", "--seed", "41",
        "--freq", str(int(clock["frequency_hz"])//1000000), "--timing-allow-fail",
        "--json", "net.json", "--asc", "test.asc", "--report", "report.json", "--detailed-timing-report")
    report = json.loads((work/"report.json").read_bytes())
    used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
    require(used.get("ICESTORM_DSP", 0) == int(hard) and used["SB_IO"] == 34, "packing changed")
    hashes = {f: digest(work/f) for f in ("dut.il", "expected.hex", "report.json", "test.asc")}
    return dict(mapped=cells, used=used, replay=65536, hashes=hashes,
                timing=timing(report, hard), unconstrained_io=t["unconstrained_io"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    model = (args.model or Path(shutil.which("yosys")).resolve().parents[1]/
             "share/yosys/ice40/cells_sim.v").resolve(strict=True)
    known = json.loads((HERE.parent/"stage50hw/device-optimized.json").read_bytes())["hashes"]
    require(digest(model) == known["model"], "unverified cell model")
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp")}
    tools.update(chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"), model=digest(model), xumi=digest(exe),
                 source=digest(HERE/"Product.xum"), bench=digest(HERE/"bench.sv"))

    def check(plan):
        with TemporaryDirectory() as tmp:
            return trial(Path(tmp), exe, model, share, *plan)

    plans = {f"{op}/{fmt}/{'dsp' if dsp else 'soft'}": (op, fmt, dsp) for op in ("umul", "smul")
             for fmt, dsp in (("rtlil", True), ("gates", True), ("rtlil", False))}
    with ThreadPoolExecutor(max_workers=4) as pool:
        cases = dict(zip(plans, pool.map(check, plans.values())))
    result = dict(tools=tools, cases=cases, target_mhz=50, seed=41, device="UP5K-SG48")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        prior["tools"]["xumi"] = tools["xumi"]
        require(result == prior, "timing archive changed")
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
