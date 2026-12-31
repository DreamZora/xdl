"""One-cycle multiply: reproduce the missing paths and qualify two placements."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess

from xumi_tools.iceproduct import require
from xumi_tools.iceproduct.__main__ import digest, run
from xumi_tools.iceproduct.timing import Sdf
from .sim import verify

HERE = Path(__file__).resolve().parent
PREV = HERE.parent/"stage51timing"
SEEDS = (41, 1, 7, 19, 83)
LAYOUTS = ("auto", "cluster", "dual")


def synth(root, compiler, op):
    root.mkdir()
    (root/"Product.xum").write_text((PREV/"Product.xum").read_text().replace("umul(", op+"("))
    def emit(kind):
        return subprocess.check_output([compiler, "Product.xum", "--emit", kind], cwd=root, timeout=15)
    timing = json.loads(emit("timing"))
    clock, = timing["clocks"]
    require(clock["port"] == "clk" and clock["frequency_hz"] == "50000000"
            and not timing["unconstrained_clocks"] and timing["unconstrained_io"] == ["rst","a","b","result"],
            "timing contract")
    (root/"dut.il").write_bytes(emit("rtlil"))
    script = ("read_rtlil dut.il; synth_ice40 -device u -top Product -dsp; "
              "check -assert; scc -expect 0; write_json net.json; write_verilog -noattr net.v")
    subprocess.run(["yosys", "-qp", script], check=True, cwd=root, timeout=60)
    baseline = json.loads((PREV/"results.json").read_bytes())["cases"][op+"/rtlil/dsp"]["hashes"]
    require(digest(root/"dut.il") == baseline["dut.il"], "changed original RTLIL")
    return baseline["test.asc"]


def trial(base, op, policy, seed, original):
    root = base/op
    out = root/f"{policy}-{seed}"
    summary = run(out, (root/"net.json").read_bytes(), (HERE/"product.toml").read_bytes(), policy, seed)
    if policy == "auto" and seed == 41:
        require(summary["products"]["test.asc"] == original, "changed original placement")
    require(summary["period_ps"] == 20000 and summary["block"].startswith("SB_MAC16_MUL_"+op[0].upper()),
            "period or sign mismatch")
    require(summary["status"] == ("violated" if policy == "auto" else "met"), "changed timing outcome")
    if policy == "cluster":
        mapped = json.loads((out/"net.json").read_bytes())
        for cell in mapped["modules"]["Product"]["cells"].values():
            cell["attributes"].pop("BEL")
        require(mapped == json.loads((root/"net.json").read_bytes()), "changed more than BEL")
    return summary


def cross(work, summary, binary):
    # Timing-driven rerouting can change the physical result. Reuse the exact
    # placement and wires. Do not accept even a single changed configuration bit.
    frozen = work/"cross"
    frozen.mkdir()
    command = [binary, "--up5k", "--package", "sg48", "--seed", str(summary["seed"]),
               "--freq", "50", "--no-pack", "--no-place", "--json", "../routed.json",
               "--asc", "test.asc", "--report", "report.json", "--sdf", "timing.sdf",
               "--detailed-timing-report"]
    if summary["slack_ps"] < 0:
        command.append("--timing-allow-fail")
    with (frozen/"log").open("w") as fp:
        subprocess.run(command, cwd=frozen, check=True, timeout=120, stdout=fp, stderr=subprocess.STDOUT)
    require((frozen/"test.asc").read_bytes() == (work/"test.asc").read_bytes(), "different ASC")
    sdf = (frozen/"timing.sdf").read_text()
    updated = Sdf(sdf)
    require(updated.wires == Sdf((work/"timing.sdf").read_text()).wires, "different wires")
    delays = {(src, int(out)): int(value) for src,out,value in re.findall(
        r"\(IOPATH ([AB]_\d+) O_(\d+) \((\d+):", sdf)}
    paths = json.loads((work/"paths.json").read_bytes())
    for p in paths:
        require(delays[p["pin"],p["output"]] == int(p["logic"].split(".")[0]), "wrong delay")
    report = json.loads((frozen/"report.json").read_bytes())
    name, = report["fmax"]
    freq = report["fmax"][name]
    edge = "posedge " + name
    path, = [t["path"] for t in report["critical_paths"] if t["from"] == t["to"] == edge]
    require([s["type"] for s in path] == ["clk-to-q","routing","logic","routing","setup"]
            and path[2]["from"]["cell"] == summary["cell"] == path[2]["to"]["cell"], "critical path")
    ps = sum(round(s["delay"]*1000) for s in path)
    require(ps == max(p["truncated_ps"] for p in paths) and freq["constraint"] == 50
            and abs(ps-1e6/freq["achieved"]) < 1, "critical path sum")
    endpoints = {}
    for net in report["detailed_net_timings"]:
        if net["driver"] == summary["cell"] and net["event"] == edge:
            i = int(net["port"].removeprefix("O_"))
            pin, = net["endpoints"]
            candidates = [p for p in paths if p["output"] == i]
            require(i not in endpoints and pin["event"] == edge and pin["port"] == "I0"
                    and {p["capture"] for p in candidates} == {pin["cell"]}, "capture")
            # detailed_net_timings contains arrival time at I0, including
            # the launch clock and excluding the capture setup requirement.
            observed = (round(max(pin["delay"])*1000) - summary["common_clock_ps"]
                        + updated.setup(pin["cell"]))
            require(observed == max(p["truncated_ps"] for p in candidates), (i, observed, "endpoint"))
            endpoints[i] = observed
    require(set(endpoints) == set(range(16)), "missing endpoint")
    return dict(critical_ps=ps, captures=[endpoints[i] for i in range(16)],
                asc=digest(frozen/"test.asc"), paths=len(paths))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    p.add_argument("--patched", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    exe = args.compiler.resolve(strict=True)
    model = Path(os.getenv("XUMI_ICE_ROOT", "/usr"))/"share/yosys/ice40/cells_sim.v"
    ops = ("umul","smul")
    summary = dict(compiler=digest(exe), original={op:synth(root/op, exe, op) for op in ops})
    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = {(op, policy, seed):pool.submit(trial, root, op, policy, seed, summary["original"][op])
                for op in ops for policy in LAYOUTS for seed in SEEDS}
        cases = {}
        for key, job in jobs.items():
            op, policy, seed = key
            row = job.result()
            cases[f"{op}/{policy}-{seed}"] = row
            print(op, policy, seed, row["slack_ps"], "ps", flush=True)
        summary["cases"] = cases
        for op in ops:
            for policy in LAYOUTS:
                require(len({cases[f"{op}/{policy}-{s}"]["products"]["net.json"] for s in SEEDS}) == 1,
                        "synthesis changed with seed")
        sims = {f"{op}/{policy}":pool.submit(verify, root/op/(policy+"-41"), op=="smul",model)
                for op in ops for policy in ("cluster","dual")}
        summary["simulation"] = {k:f.result() for k,f in sims.items()}
        (root/"results.json").write_text(json.dumps(summary,sort_keys=True,indent=2)+"\n")
        if args.compare:
            old = json.loads((HERE/"results.json").read_bytes())
            require(dict(summary, compiler=old["compiler"]) == old,"changed synthesis, placement or timing")
        if args.patched:
            binary = args.patched.resolve(strict=True)
            cross_jobs = {k:pool.submit(cross,root/k,v,binary) for k,v in cases.items()}
            results = {k:j.result() for k,j in cross_jobs.items()}
            (root/"cross.json").write_text(json.dumps(results,indent=2,sort_keys=True)+"\n")
            if args.compare:
                require(json.loads((HERE/"cross.json").read_bytes()) == results,"changed STA")
            print("identical configuration, wire delays and all endpoint maxima", len(results))


if __name__ == "__main__":
    main()
