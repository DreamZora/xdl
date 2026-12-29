"""Check a two-writer register bank and a rewired image tile against independent pin models."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from experiments.narrow_fix.levels import masks
from experiments.stage78lang.replay import bench, call, interpreter, require
from experiments.stage92.mask.clients import pack as pins, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96 import pack
from experiments.stage96.runner import EMIT, session
from experiments.stage105.unknown.__main__ import completions, ternary
from experiments.stage107.__main__ import expected, write_rows

HERE = Path(__file__).resolve().parent


def bank(w, extra=0):
    n = w + 1 + extra
    slots = [0] * 3
    rows = []

    def step(rst, ai, a, bi, b, rd):
        def view():
            selected = slots[rd] if rd < len(slots) else 0
            locked, value = divmod(selected >> extra, 1 << w)
            return dict(locked=locked, value=value, snapshot=pack(slots, n))

        row = dict(inputs=dict(rst=rst, ai=ai, a=a, bi=bi, b=b, rd=rd))
        if rows:
            row["before"] = view()
        if rst:
            slots[:] = [0] * 3
        else:
            for index, word in [(ai, a), (bi, b)]:
                if index < len(slots):
                    slots[index] = word
        row["expect"] = view()
        rows.append(row)

    step(1, 0, 1, 1, 2, 0)
    step(0, 0, 1, 0, 2, 0)
    rng = Random(130)
    for ai, bi, rd in product(range(4), repeat=3):
        step(0, ai, rng.getrandbits(n), bi, rng.getrandbits(n), rd)
    step(1, 0, 1, 1, 2, 0)
    inputs = dict(clk=1, rst=1, ai=2, a=n, bi=2, b=n, rd=2)
    return inputs, dict(locked=1, value=w, snapshot=3*n), rows


def window(w):
    n = w + 1
    inputs = dict(first=4*n, middle=4*n, last=4*n, repair=n)
    outputs = dict(columns=12*n, crop=6*n, stripe=3*n)
    rows = []
    # One-hot walk over every external bit including the replaced pixel.
    for bit in range(13*n):
        pixels = [0] * 13
        pixels[bit // n] = 1 << (bit % n)
        image = [pixels[i:i+4] for i in (0, 4, 8)]
        pins_in = dict(first=pack(image[0], n), middle=pack(image[1], n),
                       last=pack(image[2], n), repair=pixels[-1])
        image[1][2] = pixels[-1]
        columns = [p for column in zip(*image) for p in column]
        crop = [p for row in image[1:] for p in row[1:]]
        answer = dict(columns=pack(columns, n), crop=pack(crop, n), stripe=pack(image[0][1:], n))
        rows.append(dict(inputs=pins_in, expect=answer))
    return inputs, outputs, rows


def hardware(work, cmd, top, inputs, outputs, rows, artifacts):
    (work / "rows.txt").write_text("".join("".join(pins(r["inputs"], inputs)) + "\n" for r in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    samples = [(i, p, pins(r[p], outputs)) for i, r in enumerate(rows, 1)
               for p in ("before", "expect") if p in r]
    costs = {}
    for fmt in FORMATS:
        cost, sources = gate_cost(work, cmd, top, fmt, inputs, outputs)
        require((work / f"dut.{fmt}").read_text() == artifacts[fmt], (top, fmt, "CLI vs session"))
        module = json.loads((work / "generic.json").read_text())["modules"][top]
        require(list(module["ports"]) == [*inputs, *outputs], module["ports"])
        require(cost["flops"] == outputs.get("snapshot", 0), cost)
        require(bool(cost["combinational"]) == (top == "bank"), cost)
        if top == "bank":
            selectors = [c["connections"]["S"][0] for c in module["cells"].values()
                         if c["type"] == "$_MUX_"]
            cost["rd_mux"] = sum(s in module["ports"]["rd"]["bits"] for s in selectors)
            cost["other_mux"] = len(selectors) - cost["rd_mux"]
        costs[fmt] = cost
        for source in sources:
            actual = simulate(work, source, top)
            for line, (i, phase, want) in zip(actual, samples, strict=True):
                require(line.split() == want, (top, fmt, source, i, phase, want, line))
    return dict(samples=len(rows), observations=len(samples), costs=costs)


def check_types(top, artifacts):
    sig = artifacts["signature"]
    if top == "bank":
        bank_layout = sig["outputs"]["snapshot"]["layout"]
        units = artifacts["ir"]["definitions"]
        child = units[artifacts["netmap"]["paths"]["bank.writes"]]
        slot = sig["inputs"]["a"]["layout"]
        require(bank_layout["element_layout"] == slot == child["type_parameters"]["T"], slot)
        require(bank_layout == child["signals"]["planned"]["layout"]
                == units["bank"]["signals"]["slots"]["layout"], bank_layout)
    else:
        for pin, shape in [("columns", [4, 3]), ("crop", [2, 3]), ("stripe", [3])]:
            layout = sig["outputs"][pin]["layout"]
            require(layout["shape"] == shape and
                    layout["element_layout"] == sig["inputs"]["repair"]["layout"], layout)


def first_difference(diag, want):
    event = diag["event"]
    require(event["phase"] == "after" and tuple(
        event[k] for k in ("index", "signal", "expected", "actual")) == want, event)
    return event


def edits(work, exe, req, top):
    if top == "bank":
        cases = [
            ("patch.xdl", "ai, a), bi, b", "bi, b), ai, a", "E_MISMATCH"),
            ("patch.xdl", "bi, b)", "3, b)", "E_RANGE"),
            ("bank.xdl", "a = a,", "a = pack(a),", "E_TYPE"),
        ]
    else:
        cases = [
            ("window.xdl", "first[0], first[1]", "first[1], first[0]", "E_MISMATCH"),
            ("window.xdl", "Crop[2,3]", "Crop[3,2]", "E_RANGE"),
            ("window.xdl", "Columns[4,3]", "Columns[3,4]", "E_TYPE"),
        ]
    result = []
    for filename, old, new, code in cases:
        path = work / filename
        text = path.read_text()
        require(text.count(old) == 1, old)
        change = dict(req, overlays={str(path): text.replace(old, new)})
        base, failed, undo = session(work, exe, [req, change, req])
        cold, = session(work, exe, [change])
        for a, b in ((failed, cold), (base, undo)):
            for k in ("ok", "diagnostic", "artifacts", "trace"):
                require(a.get(k) == b.get(k), (filename, old, k))
        require(base["ok"] and not failed["ok"], (filename, old))
        diag = failed["diagnostic"]
        require(diag["code"] == code and diag["primary"]["column"] > 0, diag)
        edit = dict(file=filename, replace=old, with_text=new, code=code, primary=diag["primary"])
        if code == "E_MISMATCH":
            want = (2, "value", 2, 1) if top == "bank" else (1, "columns", 1, 4096)
            edit["first"] = first_difference(diag, want)
        result.append(edit)
    return result


def ice40(work, top):
    call(work, "yosys", "-qp", f"read_verilog -sv dut.sv; hierarchy -check -top {top}; "
         f"synth_ice40 -top {top} -json ice.json; check -assert")
    module = json.loads((work / "ice.json").read_text())["modules"][top]
    cells = Counter(c["type"] for c in module["cells"].values() if c["type"] != "$scopeinfo")
    require(cells["SB_RAM40_4K"] == int(top == "Ram"), cells)
    return cells


def migration(work, exe, req, cmd, typed):
    # Add a low-bit parity flag to every stored word; locked and value keep their meanings.
    bank_path = work / "bank.xdl"
    patch_path = work / "patch.xdl"
    text = bank_path.read_text().replace("word: uint[W]", "word: uint[W], parity: bit")
    inputs, outputs, rows = bank(3, extra=1)
    write_rows(work, rows, "parity.jsonl")
    overlay = {str(bank_path): text}
    request = dict(req, sim="parity.jsonl", overlays=overlay)
    result = {}
    if not typed:
        stale, = session(work, exe, [request])
        require(not stale["ok"] and stale["diagnostic"]["code"] == "E_TYPE", stale.get("diagnostic"))
        result["stale_width"] = "E_TYPE"
        overlay[str(patch_path)] = patch_path.read_text().replace("W + 1", "W + 2")
        text = text.replace("W + 1", "W + 2")
        overlay[str(bank_path)] = text
        stale, = session(work, exe, [request])
        require(not stale["ok"] and stale["diagnostic"]["code"] == "E_MISMATCH", stale.get("diagnostic"))
        result["stale_offsets"] = first_difference(stale["diagnostic"], (2, "value", 1, 2))
        overlay[str(bank_path)] = text.replace("chosen, W)", "chosen, W + 1)").replace(
            "chosen, W - 1, 0", "chosen, W, 1")
    base, changed, undo = session(work, exe, [req, request, req])
    cold, = session(work, exe, [request])
    for a, b in ((base, undo), (changed, cold)):
        require(a["ok"] and b["ok"] and a["trace"] == b["trace"] and
                a["artifacts"] == b["artifacts"], a.get("diagnostic"))
    require(changed["trace"] == expected(rows), "parity")
    if typed:
        check_types("bank", changed["artifacts"])
    result.update(files=[Path(p).name for p in overlay], rebuilt=changed["rebuilt"])
    with TemporaryDirectory() as tmp:
        for path in (bank_path, patch_path):
            (Path(tmp) / path.name).write_text(overlay.get(str(path), path.read_text()))
        result.update(hardware(Path(tmp), cmd, "bank", inputs, outputs, rows, changed["artifacts"]))
    return result


def project(work, exe, top, typed):
    libs = ["patch.xdl"] if top == "bank" else []
    for name in [top + ".xdl", *libs]:
        (work / name).write_text((HERE / ("typed" if typed else "plain") / name).read_text())
    result = {}
    for w in (1, 3, 43 if top == "bank" else 10):
        inputs, outputs, rows = (bank if top == "bank" else window)(w)
        write_rows(work, rows, "rows.jsonl")
        req = dict(version=1, top=top+".xdl", libs=libs, params=dict(W=w), emit=EMIT, sim="rows.jsonl")
        cold, warm = session(work, exe, [req, req])
        require(cold["ok"] and warm["ok"], cold.get("diagnostic"))
        require(warm["plan_reused"] and not warm["rebuilt"] and
                cold["trace"] == warm["trace"] == expected(rows) and
                cold["artifacts"] == warm["artifacts"], (top, w))
        if typed:
            check_types(top, cold["artifacts"])
        cmd = [exe, req["top"], "-P", f"W={w}"]
        for lib in libs:
            cmd.extend(["--lib", lib])
        case = hardware(work, cmd, top, inputs, outputs, rows, cold["artifacts"])
        if w == 3:
            case["ice40_sv"] = ice40(work, top)
            if typed:
                case["edits"] = edits(work, exe, req, top)
            if top == "bank":
                case["parity"] = migration(work, exe, req, cmd, typed)
        result[w] = case
    return result


def unknown(work, exe):
    widths = dict(prior=12, ai=2, a=4, bi=2, b=4)
    outputs = dict(planned=12)
    events, vectors, answers = [], [], []
    for (prior, a, b), ai, bi in product([(0x123, 5, 9), (0xAAA, 10, 10), (0xFFF, 0, 15)],
                                        ternary(2), ternary(2)):
        # Enumerate binary completions independently, then keep only unanimous bits.
        options = []
        for i, j in product(completions(ai), completions(bi)):
            words = [(prior >> (k * 4)) & 15 for k in range(3)]
            if i < 3:
                words[i] = a
            if j < 3:
                words[j] = b
            options.append(f"{pack(words, 4):012b}")
        answers.append("".join(bits[0] if len(set(bits)) == 1 else "x" for bits in zip(*options)))
        vectors.append(f"{prior:012b}{ai}{a:04b}{bi}{b:04b}")
        lhs, rhs = masks(ai), masks(bi)
        events.append((dict(clk=0, rst=0, prior=prior, ai=lhs["value"], ax=3 ^ lhs["known"],
                            a=a, bi=rhs["value"], bx=3 ^ rhs["known"], b=b), None))
    overlay = [HERE / "overlay.xdl", "--lib", HERE / "typed/patch.xdl"]
    cmd = [exe, HERE / "probe.xdl", "--lib", *overlay]
    actual = interpreter(work, cmd, outputs, events)
    for v, want, got in zip(vectors, answers, actual, strict=True):
        require(got["planned"] == want, ("interpreter", v, want, got))
    (work / "rows.txt").write_text("\n".join(vectors) + "\n")
    (work / "bench.v").write_text(bench(widths, outputs, "overlay", len(vectors)))
    for fmt in FORMATS:
        _, sources = gate_cost(work, [exe, *overlay], "overlay", fmt, widths, outputs)
        for source in sources:
            for v, want, got in zip(vectors, answers, simulate(work, source, "overlay"), strict=True):
                require(got == want, (fmt, source, v, want, got))
    return dict(samples=len(vectors), partial=sum("x" in v for v in vectors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    exe = args.candidate.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report = {}
        for top in ("bank", "window"):
            report[top] = dict(plain=project(work, exe, top, False),
                               typed=project(work, exe, top, True))
            for width, old in report[top]["plain"].items():
                new = report[top]["typed"][width]
                require(old["costs"] == new["costs"], (top, width, old, new))
                if "parity" in old:
                    require(old["parity"]["costs"] == new["parity"]["costs"], "parity cost")
        report["index_x"] = unknown(work, exe)
        ram = HERE.parents[2] / "examples/storage/ram.xdl"
        (work / "dut.sv").write_text(call(work, exe, ram, "-P", "D=256", "-P", "W=16", "--emit", "sv"))
        report["ram_256x16_ice40_sv"] = ice40(work, "Ram")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
