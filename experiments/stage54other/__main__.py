"""Independent XC7 integration through the public compiler and bind commands."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

TOP = Path("examples/stage54other/StatusMux.xum")
PACKAGE = Path("extensions/xilinx/xc7")
BENCH = Path(__file__).with_name("scan.v").resolve()
BINDING = "xilinx.xc7.mux"
PINS = ("flags[0]", "flags[1]", "flags[2]", "flags[3]", "index[0]", "index[1]")
VECTORS = [
    {"inputs": {"flags": flags, "index": index}, "expect": {"active": (flags >> index) & 1}}
    for index in range(4) for flags in range(16)
]
TRUTH = "".join(str(v["expect"]["active"]) for v in VECTORS)


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(*args, cwd=None, code=0):
    proc = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    require(proc.returncode == code, f"{args} exited {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc.stderr if code else proc.stdout


def interpret(compiler, work):
    stimuli = work / "vectors.jsonl"
    stimuli.write_text("".join(json.dumps(v) + "\n" for v in VECTORS))
    command = [compiler, TOP, "--library", f"xilinx.xc7.logic={PACKAGE}/Logic.xum"]
    rows = [json.loads(line) for line in run(*command, "--sim", stimuli).splitlines()]
    summary = rows.pop()
    require(summary == dict(checked=64, samples=64, engine="interpreter", status="ok"), summary)
    for i, (row, vector) in enumerate(zip(rows, VECTORS, strict=True), 1):
        require(row["sample"] == i and row["after"] == vector["expect"], (row, vector))
    require(run(*command, "--emit", "v") == (work / "good/model.v").read_text(), "RTL mismatch")
    return summary


def scan(root, rtl, *models):
    run("iverilog", "-g2012", "-s", "Scan", "-o", "scan", BENCH, rtl, *models, cwd=root)
    values = run("vvp", "scan", cwd=root).splitlines()
    require(len(values) == 64 and set(values) <= {"0", "1"}, (rtl, values))
    return "".join(values)


def synthesize(root, cells):
    steps = ("read_verilog bound.v; synth_xilinx -top StatusMux -family xc7 -flatten -noiopad; "
             "check -assert; write_verilog -noattr xc7.v; "
             "select StatusMux; write_json -selected -noscopeinfo xc7.json")
    (root / "yosys.log").write_text(run("yosys", "-Q", "-p", steps, cwd=root))
    module = json.loads((root / "xc7.json").read_text())["modules"]["StatusMux"]
    (instance, cell), = module["cells"].items()
    require(cell["type"] == "LUT6" and cell["parameters"]["INIT"] == TRUTH[::-1], cell)
    ports = module["ports"]
    require({k: v["direction"] for k, v in ports.items()} ==
            {"flags": "input", "index": "input", "active": "output"}, ports)
    inputs = ports["flags"]["bits"] + ports["index"]["bits"]
    output = ports["active"]["bits"]
    require(len(ports["flags"]["bits"]) == 4 and len(ports["index"]["bits"]) == 2, ports)
    require(len(output) == 1 and len(set(inputs + output)) == 7
            and all(type(n) is int for n in inputs + output), ports)
    names = dict(zip(inputs, PINS, strict=True))
    pins = cell["connections"]
    require(pins["O"] == output and len(pins) == 7, pins)
    wiring = {}
    for i in range(6):
        bit, = pins[f"I{i}"]
        wiring[f"I{i}"] = names[bit]
    wrong = [f"I{i}" for i, pin in enumerate(PINS) if wiring[f"I{i}"] != pin]
    return {"instance": instance, "cell": cell["type"], "pins": wiring, "miswired": wrong, "O": "active",
            "INIT": cell["parameters"]["INIT"], "trace": scan(root, "xc7.v", cells)}


def swap(package, pairs):
    shutil.copytree(PACKAGE, package)
    manifest = package / "package.toml"
    mapping = list(range(6))
    for a, b in pairs:
        mapping[a], mapping[b] = mapping[b], mapping[a]
    text, count = re.subn(r"\bI([0-5])\b", lambda m: f"I{mapping[int(m[1])]}", manifest.read_text())
    require(count == 6, manifest)
    manifest.write_text(text)


def check_verification(root, cells):
    report = json.loads((root / "binding.json").read_text())
    instance = report["instances"]["StatusMux.pick"]
    entry = report["definitions"][instance["definition"]]
    require(instance["binding"] == BINDING and entry["cell"] == "LUT6", entry)
    require(entry["model"]["sha256"] == digest(cells), entry["model"])
    require(entry["verification"] == {"cases": 64, "status": "passed"}, entry["verification"])
    return entry["verification"]


def experiment(compiler, cells, work):
    def bind(name, package=PACKAGE, *, top=TOP, verify=True, code=0):
        return run(sys.executable, "-m", "xumi_tools", "bind", top, "--compiler", compiler,
                   "--extension", package, "--device", "xc7", "--model", f"{BINDING}={cells}",
                   "--out", work / name, *(["--verify"] if verify else []), code=code)

    # Recreate the original authoring error without changing the checked-in project.
    first = work / "StatusMux.xum"
    first.write_text(TOP.read_text().replace("index", "channel"))
    failure = bind("initial", top=first, code=2)
    require("E_NAME:" in failure and "channel (reserved word)" in failure, failure)
    bind("good")
    good = work / "good"
    result = {
        "compiler_sha256": digest(compiler), "cells_sha256": digest(cells),
        "yosys": run("yosys", "-V").strip(),
        "iverilog": run("iverilog", "-V").splitlines()[0],
        "initial_source_sha256": digest(first),
        "initial_error": failure[failure.index("E_NAME:"):].strip(),
        "verify": check_verification(good, cells), "simulation": interpret(compiler, work),
        "model": scan(good, "model.v"), "bound": scan(good, "bound.v", cells),
        "synthesis": synthesize(good, cells),
    }
    for trace in (result["model"], result["bound"], result["synthesis"]["trace"]):
        require(trace == TRUTH, trace)
    require(not result["synthesis"]["miswired"], result["synthesis"])

    result["swaps"] = {}
    for a, b in itertools.combinations(range(6), 2):
        name = f"I{a}_I{b}"
        broken = work / f"{name}_package"
        swap(broken, [(a, b)])
        error = bind(name + "_check", broken, code=2)
        (work / f"{name}.err").write_text(error)
        match = re.search(r"E_SIM:.*case=\s*(\d+).* y expected=([01]) actual=([01])", error)
        require(match and match[2] != match[3] and "StatusMux.pick" in error, error)
        # Replay all cases, including those after the first diagnostic.
        bind(name, broken, verify=False)
        observed = scan(work / name, "bound.v", cells)
        delta = [i for i in range(64) if observed[i] != TRUTH[i]]
        require(len(delta) == 16, (name, delta))
        result["swaps"][name] = {"verify_case": int(match[1]), "mismatches": len(delta),
                                 "first_address": delta[0], "trace": observed}

    # Simultaneous data and selector swaps preserve every output. Check actual nets.
    double = work / "compensated_package"
    swap(double, [(1, 2), (4, 5)])
    bind("compensated", double)
    check_verification(work / "compensated", cells)
    alternate = synthesize(work / "compensated", cells)
    require(alternate["trace"] == TRUTH, alternate)
    require(alternate["miswired"] == ["I1", "I2", "I4", "I5"], alternate)
    require(tuple(alternate["pins"].values()) == tuple(PINS[i] for i in (0, 2, 1, 3, 5, 4)), alternate)
    result["compensated"] = alternate

    bind("restored")
    for file in ("binding.json", "bound.v", "model.v"):
        require(digest(good / file) == digest(work / "restored" / file), file)
    result["restored"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--cells", required=True, type=Path)
    parser.add_argument("--out", type=Path, help="new directory for raw results")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        work = args.out if args.out else Path(temp) / "run"
        work.mkdir(parents=True)
        result = experiment(args.compiler.resolve(), args.cells.resolve(), work)
        summary = json.dumps(result, indent=2, sort_keys=True)
        (work / "results.json").write_text(summary + "\n")
        print(summary)


if __name__ == "__main__":
    main()
