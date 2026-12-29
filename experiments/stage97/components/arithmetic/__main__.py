"""Replay the 11 arithmetic replacements; emit one JSON record per test."""
import argparse
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import bench, call, require
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from . import HERE, LIB, ROOT, CALL, inject, source
from . import vectors, unknown


def shapes():
    # One branch/word geometry per workload gets the full single-change and
    # hardware comparison. Others target specializations and engine bounds.
    for a, b in [(3, 2), (1, 1), (7, 3), (1, 65), (65, 64)]:
        w = a + b
        outputs = dict(offset=w, forward=w, carry=1, plus_over=1, plus_limit=w, plus_sat=w,
                       budget=w, borrow=1, minus_over=1, minus_limit=w, minus_sat=w)
        yield vectors.row_address, dict(A=a, B=b), outputs, w <= 5, a == 3
    for a, b, n in [(3, 2, 2), (1, 1, 2), (5, 3, 8), (64, 64, 1), (65, 65, 65)]:
        w = a + b
        outputs = dict(from_a=1, lower=a, upper=a, negative=1, amplitude=a,
                       full=w, coarse=w, boosted=w)
        yield vectors.filter_pair, dict(A=a, B=b, N=n), outputs, a <= 5, a == 3
    for w, n, k in [(11, 3, 5), (1, 1, 2), (3, 2, 3), (64, 8, 7),
                    (65, 3, 8), (128, 7, 9), (129, 9, 129)]:
        outputs = dict(short_l=w, short_r=w, full_l=w, full_r=w, aligned=1,
                       to_left=w, to_right=w, valid=1, old=n, updated=w)
        yield vectors.field_patch, dict(W=w, N=n, K=k), outputs, w <= 3, w == 11


def legacy_name(component):
    return "X" + "".join(part.capitalize() for part in component.split("_"))


def prepare(work, top, compiler, params, keep, legacy=False):
    path = work / (top + ".xdl")
    text = source(top, keep)
    if legacy:
        text = text.replace("import trial.", "import std.")
        for name in keep:
            text = text.replace(f".{name}[", f".{legacy_name(name)}[")
    path.write_text(text)
    cmd = [compiler, path.name]
    if keep:
        cmd += ["--library-root", "experiments/stdlib" if legacy else LIB]
    for k, v in params.items():
        cmd += ["-P", f"{k}={v}"]
    return text, cmd


def signatures(work, top, cmd, keep, inputs, outputs, legacy):
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    for key, pins in (("inputs", inputs), ("outputs", outputs)):
        require({k: v["width"] for k, v in sig[key].items()} == pins, (cmd, key))
    graph = json.loads(call(work, *cmd, "--emit", "map"))["definitions"]
    modules = graph[top]["instances"].values()
    origins = sorted(graph[instance["definition"]]["source"] for instance in modules)
    if legacy:
        expected = [f"experiments/stdlib/std/{legacy_name(name)}.xdl" for name in keep]
    else:
        expected = [str(LIB / "trial" / f"{name}.xdl") for name in keep]
    require(origins == sorted(expected), origins)


def controls(work, path, text, cmd, keep):
    witnesses = {}
    for name in keep:
        path.write_text(inject(text, name))
        result = subprocess.run([*cmd, "--sim", "sim.jsonl"], cwd=work, capture_output=True,
                                text=True, timeout=60)
        match = re.search(r"E_MISMATCH: sample \d+ phase=after signal=\w+ expected=\d+ actual=\d+",
                          result.stderr)
        require(result.returncode == 1 and match, (name, result.stderr[:500]))
        witnesses[name] = match.group()
    path.write_text(text)
    return witnesses


def run_engine(work, cmd, rows, jit):
    run = [*cmd, "--sim", "sim.jsonl", "--batch-size", "128"]
    if jit:
        run = [jit, *run[1:], "--engine", "orc"]
    result = subprocess.run(run, cwd=work, capture_output=True, text=True, timeout=75)
    if result.returncode and jit:
        require(result.returncode == 1 and "E_TARGET" in result.stderr and
                "128" in result.stderr and not result.stdout, (cmd, result.stderr))
        return result.stderr.strip().replace(str(LIB), "lib")
    require(not result.returncode and not result.stderr, (cmd, result.stderr[:500]))
    lines = result.stdout.splitlines()
    count = len(rows)
    require(json.loads(lines.pop()) == dict(status="ok", engine="orc" if jit else "interpreter",
                                             samples=count, checked=count), cmd)
    for i, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
        record = json.loads(line)
        require(record["sample"] == i and record["after"] == row["expect"], (cmd, i, record))
    return count


def hardware(work, top, cmd, inputs, outputs, rows):
    def pack(pins, vals):
        return [format(vals[k], f"0{w}b") for k, w in pins.items()]

    data = ["".join(pack(inputs, r["inputs"])) for r in rows]
    expected = [pack(outputs, r["expect"]) for r in rows]
    (work / "rows.txt").write_text("\n".join(data) + "\n")
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    costs = {}
    for fmt in FORMATS:
        costs[fmt], files = gate_cost(work, cmd, top, fmt, inputs, outputs)
        require(costs[fmt]["flops"] == 0, (cmd, fmt))
        for file in files:
            lines = simulate(work, file, top)
            for i, (actual, want) in enumerate(zip(lines, expected, strict=True), 1):
                require(actual.split() == want, (cmd, fmt, file, i, actual, want))
    return costs


def max_intermediate(top, params, keep, label):
    """Explicit width model of these callers, including private tree nodes."""
    if top == "field_patch":
        w = params["W"]
        if label == "narrow":
            return max(w, params["K"])
        rotate = w if "rotate" in keep else 2 * w
        patch = w + 1 if "window" in keep else w + params["N"]
        barrel = 64 + w if "shift" in keep else w
        return max(rotate, patch, params["K"], barrel)
    w = params["A"] + params["B"]
    product = w
    if any(k.endswith("_product") for k in keep):
        product = max(w, params["A"] + 64, params["B"] + 63)
    if top == "filter_pair":
        return max(product, w + params["N"] if "shift_by" in keep else w)
    return max(product, w + 2 if {"add_carry", "sub_borrow"} & set(keep) else w + 1)


def compare(work, compiler, jit, circuit, params, outputs, exhaustive, synthesize):
    top = circuit.__name__
    shape = circuit(**params)
    rows = vectors.samples(shape, exhaustive)
    (work / "sim.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    modules = [m for _, _, m in CALL.findall((HERE / (top + ".xdl")).read_text())]
    if params.get("W", 0) > 64:
        # Only the legacy fixed barrel is limited to 64 bits.
        modules.remove("shift")
    versions = {"direct": [], "legacy": modules, "combined": modules}
    if top == "field_patch":
        versions["narrow"] = []
    if top == "filter_pair" and params["A"] == 64:
        versions["native_scale"] = [m for m in modules if m != "shift_by"]
    if synthesize:
        versions.update({name: [name] for name in modules})
    result = dict(top=top, params=params, samples=len(rows), exhaustive=exhaustive, variants={})
    for label, keep in versions.items():
        legacy = label == "legacy"
        dut = "narrow_path" if label == "narrow" else top
        text, cmd = prepare(work, dut, compiler, params, keep, legacy)
        signatures(work, dut, cmd, keep, shape[0], outputs, legacy)
        if synthesize and label == "combined":
            result["faults"] = controls(work, work / (top + ".xdl"), text, cmd, keep)
        checked = run_engine(work, cmd, rows, None)
        variant = dict(components=keep, interpreter=checked, orc=run_engine(work, cmd, rows, jit))
        if synthesize:
            variant["costs"] = hardware(work, dut, cmd, shape[0], outputs, rows)
        supported = max_intermediate(top, params, keep, label) <= 128
        require(isinstance(variant["orc"], int) == supported, (cmd, variant["orc"]))
        result["variants"][label] = variant
    if synthesize:
        cases = result["variants"]
        require(cases["legacy"]["costs"] == cases["combined"]["costs"], (top, cases))
    return result


def boundaries(work, compiler):
    for top, params, name, rule in [
        ("field_patch", dict(W=65), "shift", "W <= 64"),
        ("row_address", dict(B=66), "unsigned_product", "B <= 65"),
        ("filter_pair", dict(B=66), "signed_product", "B <= 65"),
    ]:
        _, cmd = prepare(work, top, compiler, params, [name])
        error = call(work, *cmd, "--emit", "ir", fails=True)
        require(f"E_CONSTRAINT: {rule} failed" in error and f"{name}.xdl:" in error, error)
        yield dict(top=top, params=params, rejection=error.replace(str(LIB), "lib"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xdl")
    parser.add_argument("--orc", type=Path, default=ROOT / "target/stage92/finalorc/release/xdl")
    args = parser.parse_args()
    compiler, jit = (path.resolve(strict=True) for path in (args.compiler, args.orc))
    with TemporaryDirectory() as folder:
        work = Path(folder)
        archive = subprocess.check_output(["git", "archive", "728c782b", "experiments/stdlib/std"], cwd=ROOT)
        with tarfile.open(fileobj=BytesIO(archive)) as old:
            old.extractall(path=work, filter="data")
        for shape in shapes():
            print(json.dumps(compare(work, compiler, jit, *shape)), flush=True)
        for result in boundaries(work, compiler):
            print(json.dumps(result))
        cold = unknown.check(work, compiler)
        print(json.dumps({"cold": cold}))


if __name__ == "__main__":
    main()
