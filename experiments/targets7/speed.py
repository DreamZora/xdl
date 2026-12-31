"""A separate speed-grade intervention, with a single fixed ECP5 logic mapping."""
import gzip
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..project_manifest.__main__ import canonical, digest
from ..stage7d.measure import digest as sha, version
from ..syntax.verify_rtl import run
from . import CASES, HERE
from .backend import synth
from .front import server, save, frontend
from .run import restore

ARGS = ["--25k", "--package", "CABGA381", "--seed", "41", "--freq", "100", "--router", "router1",
        "--placer", "heap", "--lpf-allow-unconstrained", "--json", "mapped.json", "--report",
        "report.json", "--write", "physical.json", "--detailed-timing-report"]
SCRIPT = "read_verilog design.v; synth_ecp5 -top PipeAdd -json mapped.json; check -assert; write_verilog -noattr mapped.v"
GRADES = ("6", "8", "6")
NET = "$glbnet$clk$TRELLIS_IO_IN"


def audit(payload, grade):
    design, report = payload["design"], payload["report"]
    settings = design["settings"]
    if ([settings[k] for k in ("arch.type", "arch.package", "arch.speed")] !=
            ["lfe5u_25f", "CABGA381", grade] or int(settings["route"], 2) != 1):
        raise ValueError("wrong device, speed or routing")
    cells = design["cells"]
    expected = {(name, p) for name, cell in cells.items() if cell["type"] == "TRELLIS_FF"
                for p in ("M", "DI") if cell["connections"].get(p)}
    seen = [(e["cell"], e["port"]) for net in report["detailed_net_timings"] for e in net["endpoints"]]
    if (len(expected) != 13 or len(seen) != 18
            or set(seen) != expected | {(f"sum[{i}]$tr_io", "I") for i in range(5)}):
        raise ValueError("missing physical endpoint")
    chain, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == "posedge "+NET]
    if (chain[0]["type"] != "clk-to-q" or chain[-1]["type"] != "setup"
            or any(a["to"] != b["from"] for a, b in zip(chain, chain[1:]))):
        raise ValueError("broken synchronous path")
    ps = sum(round(1000*step["delay"]) for step in chain)
    hz = report["fmax"][NET]
    if hz["constraint"] != 100 or abs(1e6/hz["achieved"] - ps) > 0.01:
        raise ValueError("critical path sum differs from fmax")
    return dict(delay_ps=ps, slack_ps=10000-ps, path=chain, pins=sorted(map(list, seen)))


def route(work, share, mapped, grade):
    (work/"mapped.json").write_text(mapped)
    args = ["nextpnr-ecp5", "--speed", grade, *ARGS]
    if os.environ.get("XUMI_ECP_ROOT"):
        args = ["bwrap", "--ro-bind", "/", "/", "--bind", work, work,
                "--ro-bind", share, "/usr/share", *args]
    run(work, *args)
    return dict(design=json.loads((work/"physical.json").read_text())["modules"]["top"],
                report=json.loads((work/"report.json").read_text()))


def measure(compiler, out, rounds):
    out.mkdir(exist_ok=True, parents=True)
    share = Path(os.environ.get("XUMI_ECP_ROOT", "/usr")).resolve()/"share"
    tool = "nextpnr-ecp5"
    models = Path(shutil.which("yosys")).resolve().parents[1]/"share/yosys/ecp5"
    env = dict(version=version(tool, "--version"), tool=sha(Path(shutil.which(tool))),
               chipdb=sha(share/"nextpnr/ecp5/chipdb-25k.bin"),
               tools={k: sha(Path(shutil.which(k))) for k in ("iverilog", "vvp", "yosys", "yosys-abc")},
               compiler=sha(compiler), models={p.name: sha(p) for p in models.glob("cells*")})
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp).resolve()
        save(work, CASES[0])
        with server(work, compiler) as child:
            data, _ = frontend(child, CASES[0])
        (work/"design.v").write_text(data["v"])
        mapped = synth(work, SCRIPT)
        run(work, "iverilog", "-g2012", "-I"+str(models), "-DFLIP=0", "-s", "tb", "-o", "sim",
            str(models/"cells_sim.v"), "mapped.v", str(HERE/"mapped.sv"))
        if "checked 256 sums" not in run(work, "vvp", "sim").splitlines():
            raise ValueError("partial ECP5 simulation")
        env.update(rtl=digest(data["v"]), mapped=digest(mapped), args=ARGS)
        reports, rows = {}, []
        for i in range(rounds):
            cache = {}
            for j, grade in enumerate(GRADES):
                row = dict(round=i, grade=grade, hit=j==2)
                order = ["warm", "clean"] if (i+j)%2==0 else ["clean", "warm"]
                row["first"] = order[0]
                for mode in order:
                    live = cache if mode=="warm" else {}
                    with TemporaryDirectory(dir=work) as path:
                        start = perf_counter_ns()
                        key = digest([env, grade])
                        if (key in live) != (mode=="warm" and j==2):
                            raise ValueError("wrong speed cache hit")
                        if key not in live:
                            payload = route(Path(path), share, mapped["data"], grade)
                            live[key] = dict(key=key, sha256=digest(payload), payload=payload)
                        payload = restore(live[key], key)
                        audit(payload, grade)
                        row[mode] = perf_counter_ns()-start
                    if reports.setdefault(grade, payload) != payload:
                        raise ValueError(f"different speed {grade} results")
                rows.append(row)
            print(f"ECP5 round {i+1}", flush=True)
        (out/"speed.json.gz").write_bytes(gzip.compress(canonical(
            dict(env=env, reports=reports, samples=rows)).encode(), mtime=0))
