"""Exercise typed array endpoints, dynamic reads and static permutations."""

import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage6a.oracle import vectors_text
from ..stage13.cases import Case
from ..stage13.hardware import logic
from ..stage78lang.replay import call, require
from ..stage92.mask.replay import simulate
from ..stage96 import pack
from ..stage96.runner import EMIT, session
from ..stage105 import __main__ as explicit
from . import column_cost

HERE = Path(__file__).resolve().parent


def temperature(n, w):
    """Use signed integers for the comparison; encode only at the boundary."""
    limit = 1 << (w-1)
    readings = sorted({-limit, -1, 0, limit-1})
    masks = sorted({0, (1 << n)-1, *(1 << i for i in range(n))})
    vectors = []
    for step, mask, probe in product(range(len(readings)), masks, range(1 << explicit.width(n))):
        bank = [readings[(step+i) % len(readings)] for i in range(n)]
        samples = pack([x % (2*limit) for x in bank], w)
        selected = bank[probe] if probe < n else 0
        present = (mask >> probe) & 1
        vectors.append((dict(samples=samples, installed=mask, probe=probe),
                        dict(present=present, reading=selected % (2*limit),
                             alarm=int(present and selected < 0))))
    return Case("temperature", dict(N=n, W=w), dict(samples=n*w, installed=n, probe=explicit.width(n)),
                dict(present=1, reading=w, alarm=1), vectors)


def prepare(work, case, native):
    if not native and case.name != "temperature":
        mode = "lanes" if case.name == "transpose" else "mux"
        return explicit.prepare(work, case, mode)
    source = HERE if native else HERE / "plain"
    top = case.name + ".xdl"
    files = [source / top]
    if case.name in ("interrupts", "profiles"):
        files.append(source / "transpose.xdl")
    if case.name == "profiles":
        files.append(HERE.parent / "stage96/sum_tree.xdl")
    for file in files:
        (work / file.name).write_bytes(file.read_bytes())
    req = dict(version=1, params=case.params, top=top, libs=[p.name for p in files[1:]], emit=EMIT)
    if not native:
        req["library_roots"] = [str(explicit.STD)]
    return req


def inspect(case, artifacts):
    ir = artifacts["ir"]
    units = ir.get("definitions", {case.name: ir})
    top = units[case.name]["signals"]
    signature = artifacts["signature"]
    if case.name == "temperature":
        n, w = case.params.values()
        require(top["bank"]["layout"] == dict(name="Readings", width=n*w, shape=[n],
                                              element=f"sint[{w}]"), top["bank"])
        require(top["enabled"]["layout"] == dict(name="Channels", width=n, shape=[n],
                                                 element="bit"), top["enabled"])
        require(signature["outputs"]["reading"]["type"] == f"sint[{w}]", signature)
        return
    r, c = case.params["R"], case.params["C"]
    w = case.params.get("W", 1)
    grid = dict(name="Grid", width=r*c*w, shape=[r, c], element=f"uint[{w}]")
    columns = dict(grid, name="Columns", shape=[c, r])
    signal = {"interrupts": "pending", "transpose": "words"}.get(case.name, "tile")
    require(top[signal]["layout"] == grid, top[signal])
    if case.name == "transpose":
        require(signature["inputs"]["words"]["layout"] == grid and
                signature["outputs"]["columns"]["layout"] == columns, signature)
    elif case.name in ("profiles", "interrupts"):
        key = "by_col" if case.name == "profiles" else "grouped"
        unit = artifacts["netmap"]["paths"][f"{case.name}.{key}"]
        ports = units[unit]["signals"]
        require(ports["words"]["layout"] == grid and ports["columns"]["layout"] == columns, unit)


def coordinate_map(artifacts, case, source):
    # A native static read can lower to nested slices, one per axis.
    ir = artifacts["ir"]
    pins = artifacts["netmap"]["definitions"]["transpose"]["signals"]
    lines = source.read_text().splitlines()
    r, c, w = case.params.values()
    result = {}
    for i, j in product(range(r), range(c)):
        key = f"lane$gen${i}${j}"
        signal = pins[key]
        node = ir["nodes"][ir["signals"][key]["bind"]]
        require(node["width"] == w, (key, node))
        low = 0
        while node["op"] == "slice":
            low += node["low"]
            node = ir["nodes"][node["args"][0]]
        require(node["op"] == "ref" and node["signal"] == "words" and low == (i*c+j)*w, key)
        loc = signal["source"]
        require(lines[loc["line"]-1][loc["column"]-1:loc["end_column"]-1] == "lane", key)
        for fmt in explicit.FORMATS:
            pin = signal[fmt]
            line = artifacts[fmt].splitlines()[pin["line"]-1]
            require(pin["name"] == key and key in line, (fmt, key, pin, line))
        result[f"{i},{j}"] = dict(name=key, words_lsb=low, columns_lsb=(j*r+i)*w,
                                  source=loc, declarations={f: signal[f]["line"] for f in explicit.FORMATS})
    return result


def synthesize_modules_first(work, case):
    # Isolate the mux network: finish synthesis of each unchanged reduction
    # before flattening the five instances. Reuse the same bench and vectors.
    expected = [explicit.bits(after, case.outputs) for _, after in case.vectors]
    counts = {}
    for fmt, reader in explicit.FORMATS.items():
        call(work, "yosys", "-q", "-p",
             f"{reader} dut.{fmt}; hierarchy -check -top profiles; proc; check -assert; "
             "synth -noabc; flatten; opt_clean; check -assert; scc -expect 0; "
             "write_json modules.json; write_verilog -noattr modules.v")
        module = json.loads((work / "modules.json").read_text())["modules"]["profiles"]
        area = logic(module)
        require(area["flops"] == 0, area)
        actual = [row.split() for row in simulate(work, "modules.v", case.name)]
        require(actual == expected, (case.key, fmt, "module-first replay differs"))
        cells = Counter(c["type"] for c in module["cells"].values() if c["type"] != "$scopeinfo")
        counts[fmt] = dict(cells=dict(sorted(cells.items())), **area)
    return counts


def replay(work, compiler, case, native):
    req = prepare(work, case, native)
    (work / "stim.jsonl").write_text(vectors_text(case))
    req["sim"] = "stim.jsonl"
    cold, warm = session(work, compiler, [req, req])
    require(cold["ok"] and warm["ok"], cold.get("diagnostic"))
    require(not cold["plan_reused"] and warm["plan_reused"] and not warm["rebuilt"], case.key)
    require(cold["trace"] == warm["trace"] and cold["artifacts"] == warm["artifacts"], case.key)
    require([v["after"] for v in warm["trace"] if "after" in v] ==
            [expect for _, expect in case.vectors], case.key)
    artifacts = cold["artifacts"]
    if native:
        inspect(case, artifacts)
    metrics = explicit.coordinates(artifacts, case, None)
    if case.name == "transpose":
        pins = coordinate_map(artifacts, case, work / req["top"])
        metrics["words_checked"] = len(pins)
        if case.params == dict(R=3, C=5, W=7):
            metrics["pins"] = pins
    metrics["area_depth"] = explicit.hardware(work, case, artifacts)
    if case.name == "profiles":
        metrics["modules_first"] = synthesize_modules_first(work, case)
        if case.params["R"] > 1:
            metrics["cones"] = column_cost.trace(work, case, metrics["area_depth"])
    return metrics


def mutations():
    yield "profiles", "row_column_swap", "Grid[R, C]", "Grid[C, R]", "E_TYPE"
    yield "profiles", "raw_bus", "words = tile", "words = words", "E_TYPE"
    yield "profiles", "reordered_return", "Columns[C, R]", "Columns[R, C]", "E_TYPE"
    yield "transpose", "static_overrun", "words[r][c]", "words[r][C]", "E_RANGE"
    yield "transpose", "lost_row", "words[r][c]", "words[0][c]", "E_MISMATCH"
    yield "interrupts", "missed_axis", "device, priority_id)", "device, 0)", "E_MISMATCH"
    yield "temperature", "lose_sign", "Readings[N]: sint", "Readings[N]: uint", "E_TYPE"


def edits(work, compiler):
    result = {}
    for name, label, old, new, code in mutations():
        case = (temperature(5, 4) if name == "temperature" else
                explicit.circuit(name, 3, 5, 1 if name == "interrupts" else 2))
        req = prepare(work, case, True)
        req["sim"] = "stim.jsonl"
        (work / req["sim"]).write_text(vectors_text(case))
        path = work / req["top"]
        text = path.read_text()
        require(text.count(old) == 1, label)
        changed = dict(req, overlays={str(path): text.replace(old, new)})
        clean, = session(work, compiler, [changed])
        base, bad, restored = session(work, compiler, [req, changed, req])
        require(base["ok"] and restored["ok"] and not bad["ok"] and not clean["ok"], label)
        require(all(base[k] == restored[k] for k in ("trace", "artifacts")), label)
        diag = bad["diagnostic"]
        require(diag == clean["diagnostic"] and diag["code"] == code, (label, diag))
        loc = diag["primary"]
        require(loc and loc["column"] < loc["end_column"], loc)
        result[label] = dict(code=code, primary=loc)
        if code == "E_MISMATCH":
            event = diag["event"]
            require(base["trace"][:event["index"]-1] == bad["trace"] == clean["trace"], event)
            result[label]["event"] = event
    return result


def resize(work, compiler):
    requests = []
    for r, c in [(3, 5), (5, 3)]:
        case = explicit.circuit("profiles", r, c, 2)
        req = prepare(work, case, True)
        req["sim"] = f"swap{r}.jsonl"
        (work / req["sim"]).write_text(vectors_text(case))
        requests.append(req)
    fresh, = session(work, compiler, [requests[1]])
    initial, warm, restored = session(work, compiler, [*requests, requests[0]])
    for ref, switch in [(fresh, warm), (initial, restored)]:
        require(ref["ok"] and switch["ok"] and not switch["plan_reused"], switch.get("diagnostic"))
        require(all(switch[k] == ref[k] for k in ("trace", "artifacts")), "stale shape")
    return [dict(rebuilt=x["rebuilt"], reused=x["reused"]) for x in (initial, warm, restored)]


def cases():
    shapes = [(1, 1, 1), (1, 3, 3), (2, 3, 1), (3, 5, 7), (5, 3, 2), (3, 1, 65)]
    for name in ("pick_2d", "transpose"):
        for dims in shapes:
            yield explicit.circuit(name, *dims)
    for dims in [(3, 5, 7), (1, 3, 3)]:
        yield explicit.circuit("profiles", *dims)
    for dims in [(5, 3, 1), (2, 3, 1)]:
        yield explicit.circuit("interrupts", *dims)
    for dims in [(1, 1), (5, 4), (2, 65), (3, 129)]:
        yield temperature(*dims)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    baseline = args.baseline.resolve(strict=True)
    compiler = args.compiler.resolve(strict=True)
    matrix = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for case in cases():
            matrix[case.key] = dict(samples=len(case.vectors),
                                    explicit=replay(work, baseline, case, False),
                                    native=replay(work, compiler, case, True))
        result = dict(matrix=matrix, edits=edits(work, compiler), resize=resize(work, compiler))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
