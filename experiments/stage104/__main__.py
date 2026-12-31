"""Replay public signed arithmetic, quantization and edit/recovery contracts."""
import argparse
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage95.signed import check, cost, faults
from experiments.stage95.signed.check import FORMATS, ROOT, equal, run, signed
from experiments.stage95.signed.review import storage

HERE = Path(__file__).resolve().parent


def check_comb(work, cmd, top, inputs, outputs, rows):
    check.trace(work, cmd, rows)
    check.bench(work, top, inputs, outputs, rows)
    area = {}
    for fmt, suffix in FORMATS.items():
        name = top + suffix
        (work / name).write_text(run(work, *cmd, "--emit", fmt))
        if fmt in ("rtlil", "gates"):
            run(work, "yosys", "-qp", f"read_rtlil {name}; write_verilog -noattr raw.v")
            check.replay(work, "raw.v", len(rows))
        area[fmt] = check.combinational(work, top, fmt, name, len(rows))["cells"]
    return area


def order(work, compiler, w):
    inputs = dict(a=w, b=w, k=8)
    outputs = dict(minimum=w, maximum=w, delta=w, shifted=w, repeated=2*w,
                   positive=1, negative=1, nonpositive=1, nonnegative=1)
    size = 1 << w
    bound = size // 2
    values = range(-bound, bound) if w <= 3 else (-bound, -bound+1, -1, 0, 1, bound-1)
    shifts = range(256) if w <= 3 else sorted({0, 1, 63, 64, 127, 128, w-1, w, w+1, 255})
    rows = []
    for a, b, k in product(values, values, shifts):
        pins = dict(a=a % size, b=b % size, k=k)
        expected = dict(minimum=min(a, b) % size, maximum=max(a, b) % size,
                        delta=(a-b) % size, shifted=(a << k) % size, repeated=(a % size)*(size+1),
                        positive=int(a > 0), negative=int(a < 0), nonpositive=int(a <= 0),
                        nonnegative=int(a >= 0))
        rows.append((pins, None, expected))
    cmd = [compiler, HERE / "order.xum", "-P", f"W={w}"]
    graph = json.loads(run(work, *cmd, "--emit", "ir"))
    equal(graph["format"], "xumi-ir-v2", "order")
    area = check_comb(work, cmd, "order", inputs, outputs, rows)
    return dict(width=w, vectors=len(rows), cells=area)


def compare_zero(work, compiler):
    # An unwritten RAM supplies all unknown bits. Both operands are three bits.
    source = (check.HERE / "typed/Memory.xum").read_text()
    samples = [dict(clk=0, rst=0, store=0, payload=v, holes=h, limit=0)
               for v, h in product(range(8), repeat=2) if not v & h]
    raw = "".join(json.dumps(dict(inputs=s)) + "\n" for s in samples)
    answers = {}
    for greater, le in (("mixed > 0", "mixed <= 0"), ("0 < mixed", "0 >= mixed")):
        text = source.replace("mixed > limit", greater).replace("mixed <= limit", le)
        (work / "Memory.xum").write_text(text)
        output = run(work, compiler, "Memory.xum", "--events", "-", "--known-bits", stdin=raw)
        lines = [json.loads(s) for s in output.splitlines()]
        equal(lines.pop()["events"], len(samples), greater)
        answers[greater] = [line["after"] for line in lines]
    differences = []
    for i, sample in enumerate(samples):
        a, b = (rows[i] for rows in answers.values())
        values = {signed(sample["payload"] | (x & sample["holes"]), 3) for x in range(8)}
        for name, truth in (("bigger", {int(x > 0) for x in values}),
                            ("less_equal", {int(x <= 0) for x in values})):
            for pin in (a[name], b[name]):
                if pin["known"]:
                    equal({pin["value"]}, truth, sample)
            # The uninitialized sign in x00 participates in both terms of
            # !sign & nonzero; this one mathematically fixed case may lose precision.
            if len(truth) == 1 and values != {-4, 0}:
                equal(a[name]["known"], 1, (sample, name))
            if a[name] != b[name]:
                differences.append(dict(sample=sample, pin=name, right=a[name], left=b[name]))
    return dict(cases=len(samples), differences=differences)


def scale_vectors(w, f, n):
    width = 2 * w + 2
    inputs = dict(a=w, b=w, bias=width-1)
    outputs = dict(total=width, rounded=width+1-f, result=n, inexact=1, overflow=1)
    rows = []
    bound = 1 << (n-1)
    for a, b, bias in product(*(range(1 << k) for k in inputs.values())):
        full = signed(a, w)*signed(b, w) + signed(bias, width-1)
        exact = Fraction(full, 1 << f)
        rounded = round(exact)
        clipped = max(-bound, min(rounded, bound-1))
        out = dict(total=full, rounded=rounded, result=clipped, inexact=int(rounded != exact),
                   overflow=int(rounded != clipped))
        pins = {key: x % (1 << outputs[key]) for key, x in out.items()}
        rows.append((dict(a=a, b=b, bias=bias), None, pins))
    return inputs, outputs, rows


def scale(work, compiler, w, f, n):
    # Unlike the old MAC, the interface exposes every bit before quantization.
    source = HERE / "scale.xum"
    cmd = [compiler, source, "--library-root", ROOT / "stdlib",
           "-P", f"W={w}", "-P", f"F={f}", "-P", f"N={n}"]
    inputs, outputs, rows = scale_vectors(w, f, n)
    sig = json.loads(run(work, *cmd, "--emit", "signature"))
    equal(sig["format"], "xumi-signature-v2", source)
    for port, width in (inputs | outputs).items():
        pin = sig["inputs" if port in inputs else "outputs"][port]
        expected = "bit" if port in ("inexact", "overflow") else f"sint[{width}]"
        equal(pin["type"], expected, port)
    graph = json.loads(run(work, *cmd, "--emit", "ir"))
    equal(graph["format"], "xumi-project-v2", source)
    for symbol, definition in graph["definitions"].items():
        version = 2 if symbol == graph["top"] else 1
        equal(definition["format"], f"xumi-ir-v{version}", symbol)
    area = check_comb(work, cmd, "scale", inputs, outputs, rows)

    # The signed one-bit alphabet {-1, 0} has no negative product.
    fault = None
    if w > 1:
        sign = "bit_at(product, 2 * W - 1)"
        equal(source.read_text().count(sign), 1, sign)
        cmd[1] = work / "fault.xum"
        cmd[1].write_text(source.read_text().replace(sign, sign + " & 0"))
        raw = "".join(json.dumps(dict(inputs=ins)) + "\n" for ins, _, _ in rows)
        lines = run(work, *cmd, "--sim", "-", stdin=raw).splitlines()
        equal(len(lines), len(rows)+1, "faulted series")
        for i, ((ins, _, out), line) in enumerate(zip(rows, lines[:-1], strict=True), 1):
            actual = json.loads(line)["after"]
            if actual != out:
                equal(actual["total"], (out["total"] + (1 << (2*w))) % (1 << outputs["total"]), i)
                fault = dict(sample=i, inputs=ins, expected=out, actual=actual)
                break
        if fault is None:
            raise ValueError("bad product extension remained hidden")
    return dict(params=dict(W=w, F=f, N=n), vectors=len(rows), cells=area,
                saturated=sum(out["overflow"] for _, _, out in rows), first_bad_extension=fault)


def compare_legacy(base, candidate):
    # Quantize stays a uint client. Check its current use of the standard library as well.
    paths = [[check.HERE / "plain/Names.xum"], [ROOT / "experiments/stage91/types/WordOps.xum"]]
    for arm in ("plain", "library"):
        paths += [check.cli(arm, "Control", {"W": 3})[1:],
                  check.cli(arm, "Trial", dict(W=9, S=4, L=2))[1:]]
    paths.append(check.cli("library", "Quantize", dict(W=10, F=3, N=4))[1:])
    for args in paths:
        for fmt in (*FORMATS, "signature", "ir", "map", "netmap"):
            expected = run(ROOT, base, *args, "--emit", fmt)
            equal(run(ROOT, candidate, *args, "--emit", fmt), expected, (args, fmt))
    return len(paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    base, candidate = args.base.resolve(strict=True), args.candidate.resolve(strict=True)
    # Bind the archived stage-95 runners to this pair without modifying their old entry points.
    check.BASE = faults.BASE = base
    check.PROBE = faults.PROBE = cost.PROBE = storage.FIX = candidate
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report = dict(legacy_outputs=compare_legacy(base, candidate), old_names=faults.names(),
                      interface=faults.interface(), unknown=faults.memory(),
                      edits=faults.edits(work), mac_faults=faults.mac_faults(work))
        storage.check(work)
        report["storage_edges"] = len(list(storage.rows()))
        report["zero_order"] = compare_zero(work, candidate)
        equal(report["zero_order"]["differences"], [], "signed order around zero")
        report["order"] = [order(work, candidate, w) for w in (1, 3, 65, 129)]
        report["scale"] = [scale(work, candidate, *point)
                           for point in ((1, 1, 1), (3, 3, 3), (3, 3, 6))]
        report.update(check.measure())
        report["zero"] = [cost.measure(work, case["params"]["W"]) for case in report["control"]]
    path = HERE / "results.json"
    data = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if args.record:
        save_report(args.record, data)
    else:
        equal(data, path.read_text(), path)


if __name__ == "__main__":
    main()
