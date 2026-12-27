"""Collect the fixed-input VVP comparisons or check their saved evidence offline."""
import argparse
import json
from pathlib import Path
import re

from .freeze import ARCHIVES, HERE, PROFILE, require


RUNS = {"run8": 8, "run128": 128, "pipe8": 8, "capture8": 8}
SAVED = HERE / "results.json"


def collect(root):
    result = dict(frozen=json.loads((root / "frozen/frozen.json").read_bytes()), runs={})
    for name in RUNS:
        folder = root / name
        data = json.loads((folder / "run.json").read_bytes())
        attempt, = folder.glob("attempt-*")
        request = json.loads((attempt / "request.json").read_bytes())
        require(data["inputs"], request["inputs"], name + " captured inputs")
        require(data["process"], json.loads((attempt / "result.json").read_bytes()), name + " status")
        require(data["stdout"], (attempt / "stdout").read_text(), name + " output")
        require(data["stderr"], (attempt / "stderr").read_text(), name + " diagnostics")
        if name == "pipe8":
            child = json.loads((attempt / "work/vvp.json").read_bytes())
            require(data["vvp_returncode"], child["returncode"], name + " inner exit")
        else:
            require(list(request["executables"].values()), [result["frozen"]["binaries"]["vvp"]],
                    name + " executable")
        if name == "capture8":
            # Do not publish machine-specific temporary paths. Preserve their
            # full values locally alongside the unchanged sim and plugin files.
            result["vpi"] = {Path(path).name: sha for path, sha in request["dependencies"].items()}
            require(len(result["vpi"]), len(request["dependencies"]), "distinct module names")
        result["runs"][name] = data
    return result


def check(result):
    frozen = result["frozen"]
    stage, old = (json.loads(p.read_bytes()) for p in ARCHIVES)
    require(frozen["tools"], stage["tools"], "versions")
    original = old["profiles"][PROFILE]
    current = stage["profiles"][PROFILE]
    trace = original["trace"]
    sv = original["results"]["sv"]
    require(current["trace"], trace, "trace history")
    require(current["results"]["sv"], sv, "netlist history")
    for key in ("vectors_sha256", "samples", "observed_bits", "phases"):
        require(frozen[key], trace[key], key)
    files = frozen["files"]
    require(files["sv/input.sv"], sv["export"]["sha256"], "SV")
    require(files["sv/netlist.v"], sv["export"]["mapped_sha256"], "mapped netlist")
    require(files["compact.v"], sv["roundtrip"]["mapped"]["sha256"], "packed netlist")
    require(files["tb.v"], trace["bench_sha256"], "bench")
    require(files["trace.hex"], trace["trace_sha256"], "trace")
    require(frozen["binaries"].keys(), {"iverilog", "vvp", "yosys"}, "tools")
    require(result["vpi"].keys(), {"system.vpi", "vhdl_sys.vpi", "vhdl_textio.vpi",
                                  "v2005_math.vpi", "va_math.vpi"}, "VPI modules")
    for digest in [files["sim"], *result["vpi"].values(), *frozen["binaries"].values()]:
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("missing or invalid digest")
    require(result["runs"].keys(), RUNS.keys(), "run list")
    for name, mib in RUNS.items():
        run = result["runs"][name]
        size = mib * 1024 * 1024
        observed = run["sampled"]
        proc = run["process"]
        require(run["stack_mib"], mib, name + " requested stack")
        require(proc["stack_bytes"][0], size, name + " inherited limit")
        require(observed["limits"], [size], name + " sampled limit")
        if observed["samples"] <= 0 or observed["max_stack_map_kib"] <= 0:
            raise ValueError(f"{name}: no valid vvp stack samples")
        require(run.get("legacy_pipe", False), name == "pipe8", name + " mode")
        require(run.get("vvp_returncode", proc["returncode"]), 0, name + " vvp exit")
        require((proc["status"], proc["returncode"], proc["timeout"], proc["signal"],
                 proc["cancelled"], proc["diagnostic"], proc["orphan_pids"]),
                ("ok", 0, False, None, None, None, []), name + " completed")
        require(run["stdout"].strip(), f"PASS {trace['samples']}", name + " response")
        require(run["stderr"], "", name + " stderr")
        needed = ["sim", "trace.hex"]
        if name in ("pipe8", "capture8"):
            needed += ["compact.v", "tb.v"]
        for key in needed:
            require(run["inputs"][key], files[key], name + " " + key)
    captured = result["runs"]["capture8"]["process"]
    require(captured["dependency_errors"], [], "plugin changes")
    require(captured["resources"]["stack_soft_bytes"], [8388608], "process limit")
    if any(captured["resources"][key] <= 0 for key in ("samples", "max_stack_map_kib", "peak_rss_kib")):
        raise ValueError("incomplete resource report")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--from-runs", type=Path, help="collect run8, run128, pipe8 and capture8")
    cli.add_argument("--out", type=Path, help="write a new report")
    args = cli.parse_args()
    record = collect(args.from_runs) if args.from_runs else json.loads(SAVED.read_bytes())
    check(record)
    if args.out:
        with args.out.open("x") as out:
            json.dump(record, out, sort_keys=True, indent=2)
            out.write("\n")
    print("verified four fixed-input VVP records, 10746 cycles each")
