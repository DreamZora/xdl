"""Check the caller, the actual synthesized leaf and an equal-width fault."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[1] / "examples/stage54local"
PACKAGE = EXAMPLE / "loom"
BINDING = "loom.local.weave"


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def run(*args, **kwargs):
    process = subprocess.run(args, text=True, capture_output=True, **kwargs)
    if process.returncode:
        raise RuntimeError(f"{args} failed ({process.returncode})\n{process.stdout}{process.stderr}")
    return process.stdout


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package_files(package):
    return {name: digest(package / name) for name in
            ("package.toml", "Wires.xum", "Interleave.xum", "LaneSwitch.v")}


def inputs(i):
    return {"a": i & 15, "b": (i >> 4) & 15, "swap": i >> 8}


def expected(a, b, swap):
    # Route each set bit directly to its numeric position. No physical pin table.
    return sum(1 << (2 * bit + (word ^ swap))
               for word, value in enumerate((a, b))
               for bit in range(4) if value & (1 << bit))


ANSWERS = [expected(**inputs(i)) for i in range(512)]


def replay(directory, *sources):
    run("iverilog", "-g2012", "-s", "Bench", "-o", "sim", HERE / "bench.v",
        *sources, cwd=directory)
    rows = run("vvp", "sim", cwd=directory).splitlines()
    require(len(rows) == len(ANSWERS), len(rows))
    faults = []
    for i, row in enumerate(rows):
        index, bits = row.split()
        require(int(index) == i and re.fullmatch("[01]{8}", bits), row)
        if int(bits, 2) != ANSWERS[i]:
            faults.append(dict(inputs(i), expected=ANSWERS[i], actual=int(bits, 2)))
    return faults


def ordinary(compiler, top):
    # Copy only the two ordinary Xumi library files, without manifest or cell.
    directory = top.parent
    for name in ("Interleave.xum", "Wires.xum"):
        shutil.copy(PACKAGE / name, directory)
    command = [compiler, top.name, "--library", "loom.local.wires=Wires.xum"]
    isolated = dict(cwd=directory, env={"PATH": "/nonexistent"})
    rtl = run(*command, "--emit", "v", **isolated)
    (directory / "plain.v").write_text(rtl)
    stimulus = "".join(json.dumps({"inputs": inputs(i), "expect": {"y": y}}) + "\n"
                       for i, y in enumerate(ANSWERS))
    lines = run(*command, "--sim", "-", input=stimulus, **isolated).splitlines()
    summary = json.loads(lines.pop())
    require(summary == dict(engine="interpreter", samples=512, checked=512, status="ok"), summary)
    require([json.loads(line)["after"]["y"] for line in lines] == ANSWERS, "interpreter")
    failures = replay(directory, "plain.v")
    require(not failures, failures[:1])
    return {"simulation": summary, "plain_verilog": len(ANSWERS)}


def inspect_netlist(directory, wrong):
    modules = json.loads((directory / "netlist.json").read_text())["modules"]
    top = modules["Braid"]
    require(list(top["cells"]) == ["weave"], top["cells"])
    weave = top["cells"]["weave"]
    caller = {"first": "a", "second": "b", "flip": "swap", "result": "y"}
    require(weave["connections"] == {k: top["ports"][v]["bits"] for k, v in caller.items()},
            weave)
    wrapper = modules[weave["type"]]
    (cell,) = wrapper["cells"].values()
    require(cell["type"] == "LaneSwitch", cell)
    bits = {port: desc["bits"] for port, desc in wrapper["ports"].items()}
    pins = {"P": bits["first"][::-1], "Q": bits["second"][::-1], "S": bits["flip"],
            "D": bits["result"][6::-2], "E": bits["result"][7::-2]}
    if wrong:
        pins["P"], pins["Q"] = pins["Q"], pins["P"]
    require(cell["connections"] == pins, cell)
    logic = Counter(c["type"] for c in modules["LaneSwitch"]["cells"].values())
    require(logic, "empty physical cell")
    return {"cell": cell["type"], "pin_bits": sum(map(len, pins.values())), "gates": logic}


def hardware(directory, package, wrong):
    shutil.copy(package / "LaneSwitch.v", directory)
    run("yosys", "-q", "-p", "read_verilog bound.v LaneSwitch.v; synth -top Braid; "
        "check -assert; write_json netlist.json; write_verilog -noattr netlist.v", cwd=directory)
    leaf = inspect_netlist(directory, wrong)
    before = replay(directory, "bound.v", "LaneSwitch.v")
    after = replay(directory, "netlist.v")
    require(before == after, "post-synthesis results differ")
    if wrong:
        swapped = [dict(inputs(i), expected=y, actual=ANSWERS[i ^ 256])
                   for i, y in enumerate(ANSWERS) if inputs(i)["a"] != inputs(i)["b"]]
        require(len(before) == 480 and before == swapped, before[:1])
    else:
        require(not before, before[:1])
    return dict(leaf=leaf, rtl_cases=len(ANSWERS), netlist_cases=len(ANSWERS),
                mismatches=len(before), first=before[0] if before else None)


def bind(compiler, top, package, directory, *, select=False, wrong=False):
    command = [sys.executable, "-m", "xumi_tools", "bind", top, "--compiler", compiler,
               "--extension", package, "--device", "loom4"]
    if select:
        command.extend(["--select", BINDING])
    if wrong:
        process = subprocess.run([*command, "--verify", "--out", directory.with_name("rejected")],
                                 text=True, capture_output=True)
        error = process.stderr
        require(process.returncode and all(marker in error for marker in (
            "E_BIND", "E_SIM", BINDING, "Braid.weave")), error)
        hit = re.search(r"case=\s*(\d+).*result expected=([01]{8}) actual=([01]{8})", error)
        require(hit and hit[2] != hit[3], error)
    else:
        command.append("--verify")
    run(*command, "--out", directory)
    report = json.loads((directory / "binding.json").read_text())
    locked = report["lock"]["packages"]["loom.local"]["files"]
    require(locked == package_files(package), locked)
    (definition,) = report["definitions"].values()
    require(definition["binding"] == BINDING and definition["cell"] == "LaneSwitch"
            and definition["logical"] == "loom.local.wires.Interleave", definition)
    require(report["instances"]["Braid.weave"]["binding"] == BINDING, report["instances"])
    require(definition["model"]["sha256"] == digest(package / "LaneSwitch.v"), definition)
    verification = definition["verification"]
    if wrong:
        require(verification["status"] == "not_run", verification)
    else:
        require(verification == {"cases": 512, "status": "passed"}, verification)
    result = hardware(directory, package, wrong)
    result.update(binding=BINDING, verification=verification)
    if wrong:
        result["rejection"] = dict(exit=process.returncode, case=int(hit[1]),
                                   expected=hit[2], actual=hit[3])
    return result


def exercise(compiler, root):
    results = {"package_sha256": package_files(PACKAGE)}
    original = (EXAMPLE / "Braid.xum").read_text()
    require(original.count("Lanes") == 2, "missing caller alias")
    for alias in ("Lanes", "Alternate"):
        directory = root / alias
        directory.mkdir()
        top = directory / "Braid.xum"
        top.write_text(original.replace("Lanes", alias))
        results[alias] = ordinary(compiler, top)
        for mode in ("auto", "selected"):
            results[alias][mode] = bind(compiler, top, PACKAGE, directory / mode,
                                        select=mode == "selected")
        require(results[alias]["auto"] == results[alias]["selected"], results[alias])
    require(results["Lanes"] == results["Alternate"], "alias changed the results")
    faulty = shutil.copytree(PACKAGE, root / "crossed")
    manifest = faulty / "package.toml"
    manifest.write_text(manifest.read_text().replace("P =", "TEMP =")
                        .replace("Q =", "P =").replace("TEMP =", "Q ="))
    results["crossed"] = bind(compiler, root / "Lanes/Braid.xum", faulty, root / "fault", wrong=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    identity = digest(compiler)
    with TemporaryDirectory() as work:
        results = exercise(compiler, Path(work))
    require(digest(compiler) == identity, "compiler changed during acceptance")
    results["tools"] = {"xumi_sha256": identity, "yosys": run("yosys", "-V").strip(),
                        "icarus": run("iverilog", "-V").splitlines()[0]}
    text = json.dumps(results, indent=2, sort_keys=True) + "\n"
    if args.json:
        args.json.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
