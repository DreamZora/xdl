"""Contrast equal interfaces, checking each value against all binary completions."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage78lang.replay import bench, interpreter, require, word
from ..stage92.mask.replay import FORMATS, gate_cost, simulate
from ..stage97.components import LIB as MATH, compile_xumi
from ..stage110.bits.__main__ import GENERATED as COUNTS, patterns


HERE = Path(__file__).resolve().parent
WIDTHS = (*range(1, 9), 17, 64, 65, 129)


def expected(bits, outputs):
    """No algebra from the candidate circuits; scan each lane and convert signed values."""
    possibilities = []
    for candidate in product(*("01" if b == "x" else b for b in bits)):
        active = [i for i, bit in enumerate(reversed(candidate)) if bit == "1"]
        signed = int("".join(candidate), 2) - (int(candidate[0]) << len(bits))
        possibilities.append(dict(count=len(active), index=active[0] if active else 0,
                                  valid=int(bool(active)), magnitude=abs(signed), negative=int(signed < 0)))
    result = {}
    for pin, width in outputs.items():
        alternatives = (word(row[pin], width) for row in possibilities)
        result[pin] = "".join(group[0] if len(set(group)) == 1 else "x" for group in zip(*alternatives))
    return result


def compare(rows, trace, path):
    lost = Counter()
    for (bits, oracle), sample in zip(rows, trace, strict=True):
        for pin, expected_bits in oracle.items():
            for wanted, observed in zip(expected_bits, sample[pin], strict=True):
                if wanted != observed:
                    require(observed == "x" and "x" in bits and pin not in ("valid", "negative"),
                            (path, bits, pin, expected_bits, sample[pin]))
                    lost[pin] += 1
    return dict(lost)


def pin_cost(work, compiler, flags, outputs):
    """Expose just one component; synthesis removes the two unused functions."""
    costs = {}
    for name, pins in (("pop_count", ("count",)), ("priority_encoder", ("index", "valid")),
                       ("magnitude", ("negative", "magnitude"))):
        layout = {p: outputs[p] for p in pins}
        ports = ", ".join(f"out {pin}: " + ("bit" if pin in ("valid", "negative")
                            else f"uint[{layout[pin]}]") for pin in pins)
        w = outputs["magnitude"]
        (work / "unit.xum").write_text(f"""module unit(in data_in:uint[{w}], {ports}) {{
    inst op = monitor[W = {w}](data_in=data_in)
""" + "".join(f"    drive {pin} = op.{pin}\n" for pin in pins) + "}\n")
        cmd = [compiler, "unit.xum", "--lib", "monitor.xum", *flags]
        costs[name], _ = gate_cost(work, cmd, "unit", "sv", {"data_in": w}, layout)
    return costs


def variant(work, compiler, standard, baseline, outputs, rows):
    w = outputs["magnitude"]
    flags = ["--library-root", COUNTS, "--library-root", MATH] if baseline else [
        "--library-root", standard or HERE / "lib"]
    source = ((HERE / "previous" if baseline else HERE) / "monitor.xum").read_text()
    if standard and not baseline:
        source = source.replace("import trial.", "import std.")
    (work / "monitor.xum").write_text(source)
    cmd = [compiler, "monitor.xum", *flags, "-P", f"W={w}"]
    cold = [compiler, HERE / "cold.xum", "--lib", *cmd[1:]]
    events = []
    for bits, oracle in rows:
        value = int(bits.replace("x", "0"), 2)
        mask = value ^ int(bits.replace("x", "1"), 2)
        events.append((dict(clk=0, rst=0, value=value, mask=mask), oracle))
    losses = {"interpreter": compare(rows, interpreter(work, cold, outputs, events), "interpreter")}
    (work / "rows.txt").write_text("".join(bits + "\n" for bits, _ in rows))
    (work / "bench.v").write_text(bench(dict(data_in=w), outputs, "monitor", len(rows)))
    costs = {}
    for fmt in FORMATS:
        area, sources = gate_cost(work, cmd, "monitor", fmt, dict(data_in=w), outputs)
        require(area["flops"] == 0, (fmt, area))
        costs[fmt] = area
        for phase, source in zip(("raw", "mapped"), sources, strict=True):
            path = fmt + "." + phase
            values = (dict(zip(outputs, line.split(), strict=True)) for line in simulate(work, source, "monitor"))
            losses[path] = compare(rows, values, path)
    result = dict(whole=costs, conservative_bits=losses)
    if w in (8, 64, 65, 129):
        result["separate_sv"] = pin_cost(work, compiler, flags, outputs)
    return result


def faults(work, compiler, standard):
    """Inject plausible miswirings and verify the first wrong output after compiling."""
    top = work / "monitor.xum"
    source = (HERE / "monitor.xum").read_text()
    if standard:
        source = source.replace("import trial.", "import std.")
    args = [compiler, "monitor.xum", "--library-root", standard or HERE / "lib", "-P", "W=3",
            "--sim", "rows.jsonl"]
    outputs = dict(count=2, index=2, valid=1, magnitude=3, negative=1)
    rows = [dict(inputs=dict(data_in=n), expect={p: int(v, 2) for p, v in
            expected(word(n, 3), outputs).items()}) for n in range(8)]
    (work / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = {}
    for pin, old, new, sample in (("count", "tally.count", "pick.index", 2),
                                   ("valid", "pick.valid", "pick.index != 0", 2),
                                   ("magnitude", "absolute.magnitude", "data_in", 6)):
        original = f"drive {pin} = {old}"
        require(source.count(original) == 1, original)
        top.write_text(source.replace(original, f"drive {pin} = {new}"))
        marker = f"E_MISMATCH: sample {sample} phase=after signal={pin}"
        compile_xumi(work, *args, error=marker)
        top.write_text(source)
        restored = json.loads(compile_xumi(work, *args).splitlines()[-1])
        require(restored["checked"] == len(rows), restored)
        result[pin] = dict(sample=sample, restored=restored["checked"])
    return result


def run(compiler, standard):
    with TemporaryDirectory() as temp:
        report = dict(faults=faults(Path(temp), compiler, standard), widths={})
    for w in WIDTHS:
        outputs = dict(count=w.bit_length(), index=max(1, (w - 1).bit_length()),
                       valid=1, magnitude=w, negative=1)
        rows = [(s, expected(s, outputs)) for s in patterns(w)]
        record = dict(inputs=len(rows), partial=sum("x" in s for s, _ in rows))
        for name in ("previous", "candidate"):
            with TemporaryDirectory() as temp:
                record[name] = variant(Path(temp), compiler, standard, name == "previous", outputs, rows)
        report["widths"][w] = record
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--standard", type=Path, help="exercise shipped std.coding and std.numeric")
    opts = parser.parse_args()
    print(json.dumps(run(opts.compiler.resolve(strict=True), opts.standard and opts.standard.resolve(strict=True)),
                     sort_keys=True, indent=2))
