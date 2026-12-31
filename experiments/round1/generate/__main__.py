"""Reproduce public blocks and probe the Rust elaborator."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import platform
from subprocess import run
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from ...irq_scale import model
from .cases import EXAMPLES, fragments, splice
from .expand import Block, bounded


def chain(count):
    count = bounded("stages", count, 1, 16)
    out = Block()
    out.emit("ports", "module Chain[W: pos = 8](",
             "    in clk: clock, in rst: bit, in valid_in: bit, in data_in: uint[W], in ready_out: bit,",
             "    out ready_in: bit, out valid_out: bit, out data_out: uint[W]",
             ") where W <= 16 {", "    sync rising(clk) reset high(rst) {")
    for i in range(count):
        v, d = (f"s{i-1}.valid_out", f"s{i-1}.data_out") if i else ("valid_in", "data_in")
        r = f"s{i+1}.ready_in" if i+1 < count else "ready_out"
        w = "W + 0" if i % 2 else "W"
        out.emit(f"s{i}", f"        inst s{i} = Elastic[W = {w}](clk = clk, rst = rst,"
                 f" valid_in = {v}, data_in = {d}, ready_out = {r})")
    out.emit("outputs", "        drive ready_in = s0.ready_in",
             f"        drive valid_out = s{count-1}.valid_out",
             f"        drive data_out = s{count-1}.data_out", "    }", "}")
    return out


def replay(command, rows):
    stimuli = "".join(json.dumps({"inputs": p}) + "\n" for p, _, _ in rows)
    proc = run([*command, "--sim", "-"], input=stimuli, capture_output=True, text=True, check=True)
    *actual, meta = [json.loads(line) for line in proc.stdout.splitlines()]
    if meta["status"] != "ok" or meta["samples"] != len(rows):
        raise ValueError(meta)
    for i, ((_, after, before), result) in enumerate(zip(rows, actual, strict=True), 1):
        if result != {"after": after, "before": before if i > 1 else None, "sample": i}:
            raise ValueError(f"sample {i} expected {before}/{after}, got {result}")


def check_chain(work, binary, orc, quick):
    path = work / "Chain.xum"
    cmd = [binary, path, "--lib", EXAMPLES / "elastic/next.xdl"]
    block = chain(3)
    path.write_text(block.text())
    ir = json.loads(run([*cmd, "--emit", "ir"], capture_output=True, check=True).stdout)
    instances = ir["definitions"]["Chain"]["instances"]
    if (set(ir["definitions"]) != {"Chain", "Elastic$W$8"}
            or set(instances) != {"s0", "s1", "s2"}
            or any(x["definition"] != "Elastic$W$8" for x in instances.values())):
        raise ValueError(instances)
    # Full stages 1,2,3 hold three distinct bytes across a stall.
    def view(ready, data):
        return dict(ready_in=ready, valid_out=int(bool(data)), data_out=data)
    steps = [(1, 0, 1, 1, 0, 1, 0), (0, 1, 1, 1, 0, 1, 0), (0, 2, 1, 1, 0, 1, 0),
             (0, 3, 0, 1, 0, 0, 1), (0, 4, 0, 0, 1, 0, 1), (0, 4, 1, 1, 1, 1, 2),
             (0, 0, 1, 1, 2, 1, 3), (0, 0, 1, 1, 3, 1, 4), (0, 0, 1, 1, 4, 1, 0)]
    rows = [(dict(rst=rst, valid_in=int(bool(d)), data_in=d, ready_out=r),
             view(ar, ad), view(br, bd)) for rst, d, r, br, bd, ar, ad in steps]
    engines = {"interpreter": binary.resolve(strict=True)}
    if orc:
        engines["orc"] = orc.resolve(strict=True)
    spec = SimpleNamespace(SOURCES=(path, EXAMPLES / "elastic/next.xdl"),
                           INPUTS=dict(rst=1, valid_in=1, data_in=8, ready_out=1),
                           OUTPUTS=dict(ready_in=1, valid_out=1, data_out=8),
                           GRAPH={"Chain": {k: "Elastic$W$8" for k in instances}, "Elastic$W$8": {}},
                           FAULTS={"bypass": (path.name, "data_in = s1.data_out", "data_in = s0.data_out",
                                              (4, "after", "data_out", 1, 2))})
    case = interface(spec, rows)
    design = execute(spec, case, engines, quick)
    fault = execute(spec, case, engines, quick, "bypass")
    errors = []
    for token, replacement, code in (("ready_out = ready_out", "ready_out = s0.ready_in", "E_COMB_LOOP"),
                                     ("W + 0", "valid_in", "E_CONST"),
                                     ("W: pos = 8", "W: pos = 17", "E_CONSTRAINT")):
        path.write_text(block.text().replace(token, replacement))
        result = run([*cmd, "--emit", "ir"], capture_output=True, text=True)
        if result.returncode == 0 or result.stdout or code not in result.stderr:
            raise ValueError(result.stderr)
        errors.append(result.stderr.strip().replace(str(work)+"/", "").replace(str(EXAMPLES), "examples"))
    return dict(instances=sorted(instances), definitions=sorted(ir["definitions"]),
                samples=len(rows), diagnostics=errors, bypass=fault, design=design,
                engines={k: digest(v) for k, v in engines.items()},
                paths=len(engines) + (0 if quick else 8))


def check_tree(work, binary, banks):
    tree, bank = work / "IrqTree.xum", work / "IrqBank.xum"
    for name, build, first, last, source in fragments(banks):
        if name.startswith("Irq"):
            (work / (name+".xum")).write_bytes(splice(name, build(), first, last, source))
    rows, stats = model.suite(banks, quick=False)
    replay([binary, tree, "--lib", bank, "--lib", EXAMPLES / "irq_scale/IrqCell.xdl"], rows)
    return dict(samples=len(rows), **stats)


def measure():
    cases = list(fragments())
    costs = {}
    for name, build, first, last, source in cases:
        reproduced = splice(name, build(), first, last, source)
        if reproduced != source:
            raise ValueError(name)
        costs[name] = dict(first=first, last=last, sha256=sha256(source).hexdigest(), ns=[])
    for _ in range(101):
        for name, build, first, last, source in cases:
            start = perf_counter_ns()
            text = build().text()
            duration = perf_counter_ns() - start
            if text.encode() != b"".join(source.splitlines(True)[first-1:last]):
                raise ValueError(name)
            costs[name]["ns"].append(duration)
        cases = cases[1:] + cases[:1]
    return costs


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if args.json and args.json.resolve() in [x.resolve() for x in (args.compiler, args.orc) if x]:
        parser.error("choose a separate report path")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        result = dict(python=platform.python_version(), machine=platform.machine(),
                      compiler=sha256(args.compiler.read_bytes()).hexdigest(),
                      tools=[] if args.quick else [version("iverilog", "-V"), version("yosys", "-V")],
                      chain=check_chain(work, args.compiler, args.orc, args.quick),
                      trees=[check_tree(work, args.compiler, n) for n in (30, 31, 32, 31, 30)],
                      costs=measure())
    print("chain paths", result["chain"]["paths"], "tree samples", sum(t["samples"] for t in result["trees"]))
    for name, data in result["costs"].items():
        ns = sorted(data["ns"])
        print(name, "P50/P95 ns", ns[50], ns[95])
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
