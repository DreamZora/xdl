"""Check coordinate identity, cost, and edit recovery against independent nested lists."""
import argparse
from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_ports
from ..stage13.cases import Case
from ..stage13.hardware import logic
from ..stage78lang.replay import bench, call, require
from ..stage92.mask.replay import FORMATS, simulate
from ..stage96 import pack
from ..stage96.runner import EMIT, session
from .edits import verify

HERE = Path(__file__).resolve().parent
STD = HERE.parents[1] / "stdlib"
PICK = {"mux": HERE, "range": HERE / "range", "explicit": HERE / "explicit"}


def width(n):
    return max(1, (n-1).bit_length())


def grids(r, c, w):
    n = r*c
    limit = (1 << w) - 1
    yield [0] * n
    yield [limit] * n
    for pos in range(n):
        row = [0] * n
        row[pos] = limit
        yield row
    if n*w <= 6:
        yield from product(range(limit+1), repeat=n)
    rng = Random(105)
    for _ in range(8):
        yield [rng.getrandbits(w) for _ in range(n)]


def circuit(name, r, c, w):
    params = dict(R=r, C=c, W=w)
    inputs = dict(words=r*c*w, row=width(r), col=width(c))
    outputs = dict(value=w, valid=1)
    if name == "transpose":
        inputs, outputs = dict(words=r*c*w), dict(columns=r*c*w)
    elif name == "profiles":
        outputs.update(sums=c*(w+width(r)))
    elif name == "interrupts":
        require(w == 1, "interrupt is a single bit")
        params.pop("W")
        inputs = dict(requests=r*c, device=width(r), priority_id=width(c), ack=1)
        outputs = dict(by_priority=r*c, valid=1, clear=1)
    vectors = []
    for flat in grids(r, c, w):
        words = pack(flat, w)
        matrix = [flat[i:i+c] for i in range(0, len(flat), c)]
        columns = list(zip(*matrix, strict=True))
        transposed = pack([x for column in columns for x in column], w)
        if name == "transpose":
            vectors.append((dict(words=words), dict(columns=transposed)))
            continue
        for row, col in product(range(1 << width(r)), range(1 << width(c))):
            valid = int(row < r and col < c)
            value = matrix[row][col] if valid else 0
            if name == "interrupts":
                for ack in (0, 1):
                    vectors.append((dict(requests=words, device=row, priority_id=col, ack=ack),
                                    dict(by_priority=transposed, valid=valid, clear=ack & value)))
            else:
                after = dict(value=value, valid=valid)
                if name == "profiles":
                    after["sums"] = pack([sum(column) for column in columns], w+width(r))
                vectors.append((dict(words=words, row=row, col=col), after))
    return Case(name, params, inputs, outputs, vectors)


def prepare(work, case, variant):
    folders = {case.name: HERE}
    if case.name == "transpose":
        folders["transpose"] = HERE if variant == "lanes" else HERE / "explicit"
    else:
        folders["pick_2d"] = PICK[variant]
    if case.name in ("profiles", "interrupts"):
        folders["transpose"] = HERE
    if case.name == "profiles":
        folders["sum_tree"] = HERE.parent / "stage96"
    files = [name+".xdl" for name in folders]
    for name, folder in folders.items():
        file = name + ".xdl"
        (work / file).write_text((folder / file).read_text())
    return dict(version=1, params=case.params, top=files[0], libs=files[1:], emit=EMIT,
                library_roots=[str(STD)])


def coordinates(artifacts, case, variant):
    ir = artifacts["ir"]
    defs = ir.get("definitions", {case.name: ir})
    count = dict(nodes=sum(len(unit["nodes"]) for unit in defs.values()),
                 definitions=len(defs),
                 instances=len(artifacts["netmap"]["paths"])-1)
    if variant != "lanes":
        return count
    w = case.params["W"]
    c = case.params["C"]
    pins = {}
    signals = artifacts["netmap"]["definitions"]["transpose"]["signals"]
    for i, j in product(range(case.params["R"]), range(c)):
        key = f"lane$gen${i}${j}"
        signal = signals[key]
        node = ir["nodes"][ir["signals"][key]["bind"]]
        lo = (i*c+j)*w
        require(node["op"] == "slice" and node["low"] == lo and node["width"] == w,
                (i, j, node))
        for fmt in FORMATS:
            pin = signal[fmt]
            line = artifacts[fmt].splitlines()[pin["line"]-1]
            require(pin["name"] == key and key in line, (fmt, key, pin, line))
        pins[f"{i},{j}"] = dict(name=key, words_lsb=lo, columns_lsb=(j*case.params["R"]+i)*w,
                                line={fmt: signal[fmt]["line"] for fmt in FORMATS})
    count["pins"] = pins
    return count


def bits(values, sizes):
    return [format(values[k], f"0{w}b") for k, w in sizes.items()]


def hardware(work, case, artifacts):
    top = case.name
    (work / "bench.v").write_text(bench(case.inputs, case.outputs, top, len(case.vectors)))
    (work / "rows.txt").write_text("".join("".join(bits(ins, case.inputs))+"\n"
                                          for ins, _ in case.vectors))
    expected = [bits(outputs, case.outputs) for _, outputs in case.vectors]
    result = {}
    for fmt, reader in FORMATS.items():
        filename = "dut." + fmt
        (work / filename).write_text(artifacts[fmt])
        call(work, "yosys", "-q", "-p",
             f"{reader} {filename}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json net.json; write_verilog -noattr mapped.v")
        module = json.loads((work / "net.json").read_text())["modules"][top]
        check_ports(module, case.inputs, case.outputs)
        area = logic(module)
        require(area["flops"] == 0, area)
        if top == "transpose":
            r, c, w = case.params.values()
            ports = module["ports"]
            for i, j, b in product(range(r), range(c), range(w)):
                require(ports["columns"]["bits"][(j*r+i)*w+b] ==
                        ports["words"]["bits"][(i*c+j)*w+b], (fmt, i, j, b))
            require(area["combinational"] == 0, (fmt, area))
        for source in (filename if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            lines = simulate(work, source, top)
            for n, (want, line) in enumerate(zip(expected, lines, strict=True), 1):
                require(line.split() == want, (case.key, fmt, source, n, line, want))
        result[fmt] = [area["combinational"], area["depth"]]
    return result


def run(work, compiler, case, variant):
    req = prepare(work, case, variant)
    (work / "stim.jsonl").write_text(vectors_text(case))
    req.update(sim="stim.jsonl")
    cold, hot = session(work, compiler, [req, req])
    require(cold["ok"] and hot["ok"], cold.get("diagnostic"))
    require(not cold["plan_reused"] and hot["plan_reused"] and not hot["rebuilt"], hot["rebuilt"])
    require(cold["artifacts"] == hot["artifacts"] and cold["trace"] == hot["trace"], case.key)
    require([v["after"] for v in hot["trace"] if "after" in v] ==
            [expect for _, expect in case.vectors], case.key)
    artifacts = cold["artifacts"]
    metrics = coordinates(artifacts, case, variant)
    metrics.update(area_depth=hardware(work, case, artifacts))
    return metrics


def resize(work, compiler):
    # Same packed width, different orientation. Neither shape can reuse the old wiring.
    requests = []
    for r, c in [(3, 5), (5, 3)]:
        case = circuit("profiles", r, c, 2)
        req = prepare(work, case, "mux")
        stim = work / f"swap-{r}.jsonl"
        stim.write_text(vectors_text(case))
        requests.append(dict(req, sim=stim.name))
    clean, = session(work, compiler, [requests[1]])
    base, hot, restored = session(work, compiler, [*requests, requests[0]])
    for actual, reference in ((hot, clean), (restored, base)):
        require(actual["ok"] and reference["ok"] and not actual["plan_reused"], actual.get("diagnostic"))
        require(all(actual[k] == reference[k] for k in ("trace", "artifacts")), "stale shape")
    return [dict(rebuilt=r["rebuilt"], reused=r["reused"]) for r in (base, hot, restored)]


def edits(work, compiler):
    changes = {}
    for name in ("transpose", "profiles", "pick_2d", "interrupts"):
        case = circuit(name, 3, 5, 1 if name == "interrupts" else 2)
        req = prepare(work, case, "lanes" if name == "transpose" else "mux")
        changes.update(verify(work, compiler, case, req))
    return dict(mutations=changes, resize=resize(work, compiler))


def suite(work, compiler):
    shapes = [(1, 1, 1), (1, 3, 3), (2, 3, 1), (3, 5, 7), (5, 3, 2), (3, 1, 65)]
    result = {}
    for name, points in (("pick_2d", shapes), ("transpose", shapes),
                         ("profiles", [(3, 5, 7), (1, 3, 3)]),
                         ("interrupts", [(5, 3, 1), (2, 3, 1)])):
        for point in points:
            case = circuit(name, *point)
            variants = ("lanes", "flat") if name == "transpose" else PICK
            result[case.key] = dict(samples=len(case.vectors),
                                    designs={v: run(work, compiler, case, v) for v in variants})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        compiler = args.compiler.resolve(strict=True)
        result = dict(matrix=suite(Path(tmp), compiler), edits=edits(Path(tmp), compiler))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
