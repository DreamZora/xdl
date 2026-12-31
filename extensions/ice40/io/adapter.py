"""Check cold iCE40 pad behavior using untouched Verilog, Icarus and VVP."""
import argparse
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
import re
from shutil import which
import subprocess
import sys

MODEL = "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527"
MODES = {"verilog-2005": "-g2005", "systemverilog-2012": "-g2012"}
PIN = Path(__file__).with_name("pin.v")
EARLY = {
    "verilog-2005": ["1 0 0 0 0", "11 0 0 0 0", "21 1 1 0 0"],
    "systemverilog-2012": ["1 0 x 0 x", "11 0 x 0 x", "21 1 1 0 x"],
}
TAIL = ["31 1 1 1 1", "41 0 0 1 1", "51 0 0 0 0", "61 x x 0 0", "71 z z 0 0"]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def invoke(work, *command):
    proc = subprocess.run(command, cwd=work, capture_output=True, timeout=300)
    errors = proc.stderr.decode(errors="replace").strip()
    check(proc.returncode == 0, f"E_TOOL {command[0]} returned {proc.returncode}: {errors[-1000:]}")
    return proc.stdout, errors


def identify(work):
    tools = {}
    for command in ("iverilog", "vvp"):
        location = which(command)
        check(location, f"E_TOOL missing {command}")
        stdout, stderr = invoke(work, command, "-V")
        version = (stdout.decode() or stderr).splitlines()[0]
        check("version 12.0 (stable)" in version, f"E_VERSION {version}")
        tools[command] = dict(version=version, sha256=digest(Path(location)))
    return tools


def simulate(work, mode, top, prefix, sources):
    output = prefix+".vvp"
    cmd = ["iverilog", MODES[mode], "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
           "-s", top, "-o", output, *sources]
    _, warnings = invoke(work, *cmd)
    stdout, errors = invoke(work, "vvp", "-N", output)
    (work/(prefix+".log")).write_bytes(stdout)
    check(not errors, f"E_RUNTIME {errors[-1000:]}")
    return dict(command=cmd, warnings=warnings.splitlines(),
                init_threads=(work/output).read_bytes().count(b", $init;"))


def first_error(actual, expected):
    check(expected.strip(), "E_EMPTY expected trace is empty")
    if actual == expected:
        return None
    pairs = zip_longest(actual.splitlines(True), expected.splitlines(True))
    for line, (got, want) in enumerate(pairs, 1):
        if got != want:
            return dict(line=line, actual=got, expected=want)


def replay(*, mode, model, netlist, bench, inputs, expected, out, top="tb"):
    """Run trusted, self-contained simulation inputs in a fresh directory."""
    check(mode in MODES, "E_MODE select an explicit Icarus dialect")
    check(re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_$]*", top), "E_TOP invalid top name")
    check(digest(model) == MODEL, "E_MODEL expected unmodified Yosys 0.52 ice40/cells_sim.v")
    check(expected.read_bytes().strip(), "E_EMPTY expected trace is empty")
    files = {"cells_sim.v": model, "netlist.v": netlist, "bench.v": bench,
             "pin.v": PIN, "expected.log": expected}
    reserved = {"results.json", "probe.vvp", "run.vvp", "run.log", "probe.log"}
    for source in inputs:
        name = source.name
        check(name and name not in files and name not in reserved, f"E_NAME duplicate/reserved input {name}")
        files[name] = source
    out.mkdir(parents=True)
    for name, source in files.items():
        (out/name).write_bytes(source.read_bytes())
    hashes = {name: digest(out/name) for name in files}
    check(hashes["cells_sim.v"] == MODEL, "E_MODEL changed during copy")
    tools = identify(out)
    probe = simulate(out, mode, "io_probe", "probe", ["pin.v", "cells_sim.v"])
    probe["samples"] = (out/"probe.log").read_text().splitlines()
    check(not probe["warnings"] and probe["samples"] == EARLY[mode]+TAIL,
          "E_PROBE unknown cold output behavior")
    run = simulate(out, mode, top, "run", ["netlist.v", "cells_sim.v", "bench.v"])
    check(all(hashes[name] == digest(out/name) == digest(source) for name, source in files.items()),
          "E_CHANGED simulation input changed")
    diff = first_error((out/"run.log").read_bytes().decode(), (out/"expected.log").read_bytes().decode())
    result = dict(format="xumi-iceio-v1", mode=mode, tools=tools, inputs=hashes,
                  probe=probe, run=run, trace=digest(out/"run.log"), first_error=diff,
                  status="match" if diff is None else "mismatch")
    (out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=MODES, required=True,
                        help="applies to the entire netlist, model and testbench")
    parser.add_argument("--model", type=Path, required=True, help="original Yosys 0.52 ice40/cells_sim.v")
    parser.add_argument("--netlist", type=Path, required=True)
    parser.add_argument("--bench", type=Path, required=True)
    parser.add_argument("--top", default="tb")
    parser.add_argument("--input", type=Path, action="append", dest="inputs", default=[],
                        help="copy a data file by basename (repeatable)")
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="fresh simulation directory")
    args = parser.parse_args()
    try:
        report = replay(**vars(args))
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(report["status"] != "match")


if __name__ == "__main__":
    sys.exit(main())
