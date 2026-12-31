"""Run all logic mappings at the exact stage 51 clock, pin policy and seed."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import BASE, HERE, LATENCY, PLANS, SAMPLES, SOURCES, stimulus, trace
from .check import inventory, timing, verify
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run


def interpreter(work, cmd, mode):
    path = work/"vectors.jsonl"
    with path.open("w") as out:
        for i, (rst, a, b, result) in enumerate(trace(mode)):
            row = dict(inputs=dict(rst=rst, a=a, b=b), expect=dict(result=result))
            if i:
                row["before"] = dict(result=previous)
            out.write(json.dumps(row)+"\n")
            previous = result
    rows = run(work, *cmd, "--sim", path, "--batch-size", "256").splitlines()
    require(len(rows) == SAMPLES+1 and json.loads(rows[-1]) ==
            dict(engine="interpreter", status="ok", samples=SAMPLES, checked=SAMPLES), "short Xumi replay")


def evidence(work):
    # Strip the absolute installation prefix only on Yosys model locations.
    def locations(row):
        if "sources" in row:
            row["sources"] = ["yosys/"+s.split("/share/yosys/", 1)[1] if "/share/yosys/" in s else s
                              for s in row["sources"]]
        return row

    report = json.loads((work/"report.json").read_bytes(), object_hook=locations)
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    pins = {}
    for name, cell in cells.items():
        if cell["type"] == "ICESTORM_LC" and cell["parameters"]["DFF_ENABLE"] == "1":
            ports = cell["connections"]
            require(ports["CLK"] and ports["SR"] and not ports["CEN"], "changed control pins")
            pins[name] = [k for k in ("I0", "I1", "I2", "I3") if ports[k]]
    report["routed_register_inputs"] = pins
    return report


def trial(work, exe, model, share, name, mode, fmt):
    shutil.copyfile(SOURCES[name], work/"Product.xum")
    cmd = [exe, "Product.xum", "-P", f"MODE={mode}"]
    t = json.loads(run(work, *cmd, "--emit", "timing"))
    clock, = t["clocks"]
    require(clock["port"] == "clk" and clock["frequency_hz"] == "50000000" and not t["unconstrained_clocks"]
            and not t["exceptions"] and not t["io_budgets"], "changed timing")
    if fmt == "rtlil":
        interpreter(work, cmd, mode)
    (work/"dut.il").write_text(run(work, *cmd, "--emit", fmt))
    # Match each logic-only run in 51. The direct gate graph cannot infer a DSP.
    option = "-dsp" if fmt == "gates" else ""
    run(work, "yosys", "-q", "-p", "read_rtlil dut.il; synth_ice40 -device u -top Product "+option+
        "; check -assert; scc -expect 0; write_json net.json; write_verilog -noattr net.v")
    net = json.loads((work/"net.json").read_bytes())["modules"]["Product"]
    cells = Counter(c["type"] for c in net["cells"].values())
    constants = {}
    for key, cell in net["cells"].items():
        if cell["type"] == "SB_DFFSR":
            wires = cell["connections"]
            require(wires["C"] == net["ports"]["clk"]["bits"] and wires["R"] == net["ports"]["rst"]["bits"],
                    "different clock or reset")
            d, = wires["D"]
            if isinstance(d, str):
                constants[key+"_DFFLC"] = d

    (work/"vectors.hex").write_text(stimulus(mode))
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", model, HERE/"bench.sv", "net.v")
    require(run(work, "vvp", "sim", timeout=120).strip() == f"PASS {SAMPLES}", "short mapped replay")
    prefix = []
    if "XUMI_ICE_ROOT" in os.environ:
        prefix = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work, "--ro-bind", share, "/usr/share"]
    # Retain the failed decomposition. The selected implementation must pass unaided.
    relax = ["--timing-allow-fail"] if name == "nibbles" else []
    run(work, *prefix, "nextpnr-ice40", "--up5k", "--package", "sg48", "--seed", "41",
        "--freq", str(int(clock["frequency_hz"])//1000000), *relax,
        "--json", "net.json", "--asc", "test.asc", "--report", "report.json", "--detailed-timing-report", "--write", "routed.json")
    report = evidence(work)
    used = {k: v["used"] for k, v in report["utilization"].items() if v["used"]}
    stats = timing(report, cells["SB_DFFSR"], constants)
    summary = dict(mapped=cells, used=used, samples=SAMPLES, vectors=digest(work/"vectors.hex"),
                   rtlil=digest(work/"dut.il"), asc=digest(work/"test.asc"), mapped_v=digest(work/"net.v"),
                   constant_data=constants, unconstrained_io=t["unconstrained_io"], timing=stats)
    return summary, report


def load(folder=HERE):
    data = json.loads((folder/"results.json").read_bytes())
    reports = json.loads(gzip.decompress((folder/"reports.json.gz").read_bytes()))
    verify(data, reports)
    return data, reports


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--model", type=Path)
    cli.add_argument("--out", type=Path, help="new directory for summary and detailed reports")
    cli.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    share = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()/"share"
    model = (opts.model or Path(shutil.which("yosys")).resolve().parents[1]/
             "share/yosys/ice40/cells_sim.v").resolve(strict=True)
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "yosys-abc", "nextpnr-ice40", "iverilog", "vvp")}
    tools.update(chipdb=digest(share/"nextpnr/ice40/chipdb-5k.bin"), model=digest(model), xumi=digest(exe))
    known = json.loads(BASE.read_bytes())["tools"]
    require(all(known[k] == v for k, v in tools.items() if k != "xumi"), "unverified reference tools or model")
    files = inventory()

    def worker(key):
        with TemporaryDirectory() as temp:
            summary, report = trial(Path(temp), exe, model, share, *PLANS[key])
            print(key, summary["timing"]["achieved_mhz"], summary["timing"]["status"], flush=True)
            return summary, report

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        rows, reports = zip(*pool.map(worker, PLANS))
    data = dict(tools=tools, files=files, latency=LATENCY, target_mhz=50, seed=41, device="UP5K-SG48",
                cases=dict(zip(PLANS, rows)))
    evidence = dict(zip(PLANS, reports))
    verify(data, evidence)
    if opts.out:
        opts.out.mkdir(parents=True)
        (opts.out/"results.json").write_text(json.dumps(data, sort_keys=True, indent=2)+"\n")
        raw = json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
        (opts.out/"reports.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    else:
        prior, records = load()
        prior["tools"]["xumi"] = tools["xumi"]
        require(prior == data and records == evidence, "changed timing archive")


if __name__ == "__main__":
    main()
