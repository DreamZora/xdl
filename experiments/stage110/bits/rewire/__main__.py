"""Check permutations on each pin, including the transmission of unknown bits."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage78lang import require
from experiments.stage78lang.replay import interpreter
from experiments.stage97.components import FORMATS, compile_xumi
from experiments.stage97.components.select import outputs

HERE = Path(__file__).resolve().parent
LIB = HERE / "lib"


def patterns(width):
    if width <= 5:
        yield from map("".join, product("01x", repeat=width))
        return
    for bit in "01x":
        yield bit * width
    yield ("1x01" * width)[:width]
    for i in range(width):
        for bit in "1x":
            yield "0" * i + bit + "0" * (width - i - 1)


def reference(name, data):
    if name == "scanline":
        return data[::-1]
    # MSB first: preserve status, then emit the last payload byte first.
    payload = data[3:]
    octets = [payload[i:i+8] for i in range(0, len(payload), 8)]
    return data[:3] + "".join(reversed(octets))


def check(work, compiler, name, width, direct=False):
    top = (HERE / "direct" if direct else HERE) / (name + ".xum")
    args = ["-P", f"W={width}"]
    if not direct:
        args += ["--library-root", LIB]
    case = SimpleNamespace(name=name, key=(name, width, direct),
                           inputs={"data_in": width}, outputs={"data_out": width})
    rows = [(data, reference(name, data)) for data in patterns(width)]
    cold = (HERE / "cold.xum").read_text().replace("scanline", name)
    (work / "cold.xum").write_text(cold)
    vectors = []
    for bits, wanted in rows:
        pins = dict(clk=0, rst=0, data=int(bits.replace("x", "0"), 2),
                    mask=int("".join("1" if b == "x" else "0" for b in bits), 2))
        vectors.append((pins, {"data_out": wanted}))
    trace = interpreter(work, [compiler, "cold.xum", "--lib", top, *args], case.outputs, vectors)
    for got, (data, wanted) in zip(trace, rows, strict=True):
        require(got["data_out"] == wanted, (case.key, data, got, wanted))
    costs = outputs(work, [compiler, top, *args], case, rows)
    require(all(cost == dict(flops=0, combinational=0, depth=0) for cost in costs.values()), costs)
    return dict(top=name, width=width, direct=direct, rows=len(rows),
                unknown=sum("x" in data for data, _ in rows))


def faults(work, compiler):
    records = {}
    for name, width, wrong in [("scanline", 5, "G = W"), ("frame", 27, "G = 1")]:
        top = name + ".xum"
        src = (HERE / top).read_text()
        right = "G = 1" if name == "scanline" else "G = 8"
        (work / top).write_text(src.replace(right, wrong))
        tests = [dict(inputs=dict(data_in=x),
                      expect=dict(data_out=int(reference(name, f"{x:0{width}b}"), 2))) for x in (0, 1)]
        (work / "fault.jsonl").write_text("".join(json.dumps(row) + "\n" for row in tests))
        cmd = [compiler, top, "--library-root", LIB, "--sim", "fault.jsonl"]
        msg = compile_xumi(work, *cmd, error="E_MISMATCH: sample 2 phase=after signal=data_out")
        records[name] = msg.strip()
        (work / top).write_text(src)
        require(json.loads(compile_xumi(work, *cmd).splitlines()[-1])["checked"] == 2, name)
    msg = compile_xumi(work, compiler, "frame.xum", "--library-root", LIB, "-P", "W=14",
                      "--emit", "signature", error="E_DIV: expected exact division, got 11 / 8")
    require("frame.endian" in msg and "reverse_groups.xum:3:17" in msg, msg)
    records["partial_byte"] = "E_DIV at frame.endian, reverse_groups.xum:3:17"
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    points = []
    with TemporaryDirectory() as path:
        folder = Path(path)
        for module, widths in [("scanline", (5, 1, 13, 65, 129)), ("frame", (27, 11, 19, 75, 131))]:
            points.append(check(folder, exe, module, widths[0], direct=True))
            points.extend(check(folder, exe, module, w) for w in widths)
        report = dict(points=points, formats=list(FORMATS), all_wiring_only=True,
                      faults=faults(folder, exe))
    print(json.dumps(report, ensure_ascii=False, indent=2))
