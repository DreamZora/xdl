"""Check native limits independently of four hierarchical hardware exports."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ....stage7d.long_session import apply, encode
from ....stage7d.measure import digest, version
from . import SIZES, TOP, circuit, estimate, inventory, layout, stimulus
from .replay import replay


def run(work, args, failure=None):
    cmd = ["/usr/bin/time", "-q", "-o", "rss", "-f", "%M", "/usr/bin/prlimit",
           "--as=2147483648", "--", *args]
    begin = perf_counter_ns()
    p = subprocess.run(cmd, capture_output=True, cwd=work, timeout=120)
    cost = dict(ns=perf_counter_ns()-begin, peak_kib=int((work/"rss").read_text()))
    if failure:
        err = p.stderr.decode()
        if p.returncode != 1 or p.stdout or failure not in err:
            raise ValueError(f"expected {failure}, got {p.returncode}, {err[:200]}")
        return None, cost | dict(diagnostic=err.strip())
    if p.returncode or p.stderr:
        raise ValueError(f"unexpected {p.returncode}: {p.stderr[:300]}")
    return p.stdout, cost | dict(bytes=len(p.stdout), sha256=sha256(p.stdout).hexdigest())


def project(work, compiler, yosys, size, mixed):
    lanes = layout(size, mixed)
    rows, vectors = stimulus(lanes)
    files = circuit(lanes)
    predicted = estimate(lanes)
    apply(work, {}, files)
    (work/"run.jsonl").write_text(vectors)
    (work/"tree.xumt").write_text("timing for Tree { clock clk = 10ns }\n")
    cmd = [compiler, "Tree.xum", *[arg for f in sorted(files) if f != "Tree.xum" for arg in ("--lib", f)]]
    raw, stats = run(work, cmd+["--emit", "ir"])
    counts = inventory(json.loads(raw))
    if predicted != {k: counts[k] for k in predicted}:
        raise ValueError("generator forecast differs from elaborated hierarchy")
    costs = dict(ir=stats)
    raw, costs["map"] = run(work, cmd+["--emit", "map"])
    mapping = json.loads(raw)
    if (mapping["sources"] != {p: digest(work/p) for p in files}
            or set(mapping["definitions"]) != set(predicted["copies"])
            or (mapping["paths"] is None if size <= 65536 else mapping["paths"] is not None)):
        raise ValueError("map no longer covers the expected hierarchy")
    timing, costs["timing"] = run(work, cmd+["--timing", "tree.xumt", "--emit", "timing"],
                                  "E_LIMIT" if size > 65536 else None)
    if timing and len(json.loads(timing)["clock_bindings"]) != size:
        raise ValueError("incomplete clock bindings")
    result = dict(counts={k: v for k, v in counts.items() if k != "copies"}, costs=costs,
                  files=len(files), source_sha256=sha256(encode(mapping["sources"]).encode()).hexdigest(),
                  vectors_sha256=digest(work/"run.jsonl"), flattened_map=mapping["paths"] is not None)
    sim, costs["interpreter"] = run(work, cmd+["--sim", "run.jsonl"],
                                   "E_TARGET" if predicted["records"] > 1 << 20 else None)
    if sim:
        want = [dict(sample=n, after=a, before=b) for n, (_, a, b) in enumerate(rows, 1)]
        want.append(dict(engine="interpreter", samples=len(rows), checked=len(rows), status="ok"))
        if sim != "".join(encode(row)+"\n" for row in want).encode():
            raise ValueError("different simulated samples")
    for fmt in ("v", "sv", "rtlil", "gates"):
        data, costs[fmt] = run(work, cmd+["--emit", fmt])
        src = "dut."+fmt
        (work/src).write_bytes(data)
        if fmt in ("sv", "v") and costs[fmt]["sha256"] != mapping["outputs"][fmt]["sha256"]:
            raise ValueError("mapped output digest differs")
        read = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(fmt, "read_rtlil")
        script = f"{read} {src}; hierarchy -top Tree -check; proc; write_json net.json"
        _, cost = run(work, [yosys, "-qp", script])
        modules = json.loads((work/"net.json").read_text())["modules"]
        start = perf_counter_ns()
        paths = replay(modules, rows, predicted["copies"])
        costs[fmt]["netlist"] = dict(yosys_ns=cost["ns"], peak_kib=cost["peak_kib"],
                                     replay_ns=perf_counter_ns()-start, children=paths)
        print(size, mixed, fmt, paths, flush=True)
    # Detect the same wiring interchange even beyond the native simulator limit.
    (work / "Tree.xum").write_text(circuit(lanes, swap=True)["Tree.xum"])
    data, costs["swapped_sv"] = run(work, cmd+["--emit", "sv"])
    (work / "bad.sv").write_bytes(data)
    script = "read_verilog -sv bad.sv; hierarchy -top Tree -check; proc; write_json bad.json"
    run(work, [yosys, "-qp", script])
    modules = json.loads((work / "bad.json").read_text())["modules"]
    peer = "y16" if mixed else "y1"
    swapped = [(pins, after | {"y0": after[peer], peer: after["y0"]}, before)
               for pins, after, before in rows]
    paths = replay(modules, swapped, predicted["copies"])
    first = next(n for n, (_, a, _) in enumerate(rows, 1) if a["y0"] != a[peer])
    result["exchange"] = dict(children=paths, sample=first, signal="y0", peer=peer,
                              expected=rows[first-1][1]["y0"], actual=swapped[first-1][1]["y0"])
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    yosys = shutil.which("yosys")
    report = dict(compiler_sha256=digest(compiler), compiler=version(compiler, "--version"),
                  yosys=version(yosys, "-V"), projects={})
    for size in (SIZES[:1] if args.quick else SIZES):
        for mixed in (False, True):
            with TemporaryDirectory(prefix="xumi-scale-") as tmp:
                label = f"{size}/" + ("mixed" if mixed else "uniform")
                report["projects"][label] = project(Path(tmp), compiler, yosys, size, mixed)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
