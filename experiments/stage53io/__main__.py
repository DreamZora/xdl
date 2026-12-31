"""Run both Icarus language modes on the same six trusted HX1K routes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

from xumi_tools.iceio import MODEL, MODES, PIN, digest
from ..stage36a.audit import elaborated
from ..stage36a.oracle import require
from ..stage52cold.__main__ import CASES, base, difference, initial_window, vectors
from . import COLD, HERE, LEGACY, NATIVE

WARNINGS = [f"bench.v:7: warning: output port {port} is coerced to inout." for port in ("q", "delayed")]


def execute(mode, model, netlist, source, work, status):
    path = work/mode
    command = [sys.executable, "-m", "xumi_tools.iceio", "--mode", mode, "--model", model,
               "--netlist", netlist/"routed.v", "--bench", netlist/"bench.sv",
               "--input", source/"stimulus.txt", "--expected", source/"expected.log", "--out", path]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=360)
    require(proc.returncode == status and not proc.stderr, proc.stderr or proc.stdout[:250])
    report = json.loads(proc.stdout)
    require(json.loads((path/"results.json").read_bytes()) == report, "CLI and file disagree")
    require(report["mode"] == mode and report["run"]["command"][1] == MODES[mode] and
            report["status"] == ("match" if not status else "mismatch"), "unexpected result")
    require(report["inputs"]["cells_sim.v"] == MODEL and report["inputs"]["pin.v"] == digest(PIN),
            "changed model or probe")
    require(report["run"]["warnings"] == WARNINGS, "different I/O coercion")
    return report


def design(task, args, old):
    depth, _, key = task
    netlist = args.build/key
    out = args.out/key
    ref = old["cases"][key]
    require(digest(netlist/"routed.v") == ref["routed"] and digest(netlist/"bench.sv") == ref["bench"],
            "changed netlist or bench")
    report = dict(routed=ref["routed"], bench=ref["bench"])
    probes = {}
    tools = None
    for kind in ("base", "extra", "fault"):
        source = out/kind
        source.mkdir(parents=True)
        if kind == "base":
            stimulus, oracle = base(depth)
        elif kind == "extra":
            stimulus, oracle, _ = vectors(depth)
        else:
            rows = stimulus.splitlines()[:6]
            require(rows[4] == "0 1 d 1 d 1231 ffff", "different fault site")
            rows[4] = rows[4].replace("1231", "1230")
            stimulus = "\n".join(rows)+"\n"
            oracle = "\n".join([*oracle.splitlines()[:11], "END 6"])+"\n"
        (source/"stimulus.txt").write_text(stimulus)
        (source/"expected.log").write_text(oracle)
        item = dict(inputs=digest(source/"stimulus.txt"), expected=digest(source/"expected.log"))
        fault = kind == "fault"
        if not fault:
            require(all(item[k] == ref[kind][k] for k in ("inputs", "expected")), "new input or oracle")
        for mode in ([NATIVE] if fault else [LEGACY, NATIVE]):
            result = execute(mode, args.model, netlist, source, source, int(mode == LEGACY or fault))
            require(tools is None or tools == result["tools"], "different simulators")
            tools = result["tools"]
            require(probes.setdefault(mode, result["probe"]) == result["probe"], "probe drift")
            path = source/mode
            require(elaborated(path/"run.vvp") == ref["active"], "different cells")
            require(result["run"]["init_threads"] == (ref["active"]["ICESTORM_LC"] if mode == LEGACY else 0),
                    "unexpected initializer scheduling")
            actual = (path/"run.log").read_text()
            diff = difference(actual, oracle)
            previous = ref["fault"] if fault else ref[kind]["original" if mode == LEGACY else "control"]
            require(previous == diff, f"different trace: {key} {kind} {mode}")
            require(diff["sha256"] == result["trace"], "changed runtime log")
            first = result["first_error"]
            if first:
                require(first["line"] == (9 if fault else 1) and first["actual"] == diff["first"]["actual"]+"\n"
                        and first["expected"] == diff["first"]["expected"]+"\n", "bad first difference")
            if mode == LEGACY:
                starts = initial_window(actual, oracle)
                require(sum(2*(i-1) for i in starts) == diff["changed"], "initial window mismatch")
            item[mode] = dict(trace=result["trace"], first_error=first,
                              init_threads=result["run"]["init_threads"], status=result["status"])
        report[kind] = item
        print(key, kind, item[NATIVE]["status"], flush=True)
    return key, report, tools, probes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "out", "model"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    old = json.loads(COLD.read_bytes())
    with ThreadPoolExecutor(args.jobs) as pool:
        runs = list(pool.map(lambda item: design(item, args, old), CASES))
    tools, probes = runs[0][-2:]
    require(all(t == tools and p == probes for _, _, t, p in runs), "different tools or probes")
    results = dict(cases={k: record for k,record,_,_ in runs}, tools=tools, probes=probes,
                   pin=digest(PIN), model=digest(args.model), prior=digest(COLD), warnings=WARNINGS)
    (args.out/"results.json").write_text(json.dumps(results, indent=2, sort_keys=True)+"\n")
    if args.compare:
        require(results == json.loads((HERE/"results.json").read_bytes()), "updated stage53io report")


if __name__ == "__main__":
    main()
