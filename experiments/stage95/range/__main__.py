"""Replay dynamic reads with an independent enumeration of feasible positions."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory

from ...narrow_fix.levels import masks
from ...stage13.hardware import logic
from ...stage78lang.replay import bench, call, require
from ...stage92.mask.replay import FORMATS, simulate

HERE = Path(__file__).resolve().parent
POINTS = [(1, 1, 1), (3, 1, 2), (3, 2, 3), (3, 3, 2), (5, 2, 3),
          (8, 3, 3), (13, 4, 2), (17, 9, 7), (64, 7, 6), (65, 2, 7),
          (128, 65, 8), (129, 9, 9), (129, 129, 1), (8, 1, 129)]


def expected(data, offset, n):
    """Intersect the bits common to all legal reads and a possible invalid read."""
    choices = []
    address = masks(offset)
    for pos in range(min(1 << len(offset), len(data) - n + 1)):
        if pos & address["known"] == address["value"]:
            choices.append(data[len(data)-pos-n:len(data)-pos])
    valid = "1"
    if int(offset.replace("x", "1"), 2) + n > len(data):
        valid = "x" if choices else "0"
        choices.append("0" * n)
    return "".join(bit[0] if len(set(bit)) == 1 else "x" for bit in zip(*choices)), valid


def patterns(w, n, k):
    if w <= 5:
        for packed in product("01x", repeat=w+k):
            yield "".join(packed[:w]), "".join(packed[w:])
        return
    rng = Random(9500 + w)
    for index in sorted({0, 1, w-n, w-n+1, w-1, w, 63, 64, 127, 128, (1 << k)-1}):
        if index < 1 << k:
            for value in (0, (1 << w)-1, rng.getrandbits(w)):
                yield f"{value:0{w}b}", f"{index:0{k}b}"
    for pos in range(k):
        yield "1"*w, "0"*pos + "x" + "0"*(k-pos-1)
    for alphabet in ("01", "01x"):
        for _ in range(100):
            yield ("".join(rng.choices(alphabet, k=w)), "".join(rng.choices(alphabet, k=k)))


def event(data, offset):
    pins = dict(clk=0, rst=0)
    for name, text in (("data", data), ("offset", offset)):
        m = masks(text)
        pins[name] = m["value"]
        pins[name[0]+"x"] = (1 << len(text)) - 1 - m["known"]
    return json.dumps(dict(inputs=pins)) + "\n"


def decode(pin, width):
    return "".join(v if k == "1" else "x" for v, k in zip(
        format(pin["value"], f"0{width}b"), format(pin["known"], f"0{width}b"), strict=True))


def check(rows, observations, exact_valid):
    extra = Counter()
    for i, ((inputs, truth), observed) in enumerate(zip(rows, observations, strict=True), 1):
        for pin, answer, actual in zip(("value", "valid"), truth, observed, strict=True):
            if actual == answer:
                continue
            require("x" in "".join(inputs) and all(a == b or b == "x"
                    for a, b in zip(answer, actual, strict=True)), (i, inputs, pin, answer, actual))
            extra[pin] += 1
    require(not exact_valid or not extra["valid"], extra)
    return dict(extra)


def verify(work, exe, lib, params):
    w, n, k = params
    opts = [opt for name, x in zip("WNK", params) for opt in ("-P", f"{name}={x}")]
    rows = [(pair, expected(*pair, n)) for pair in patterns(*params)]
    (work / "events").write_text("".join(event(*ins) for ins, _ in rows))
    (work / "rows.txt").write_text("".join(a+b+"\n" for (a, b), _ in rows))
    (work / "bench.v").write_text(bench(dict(data=w, offset=k), dict(value=n, valid=1),
                                         "Field", len(rows)))
    stats = dict(inputs=len(rows), partial=sum("x" in a+b for (a, b), _ in rows))
    for kind in ("explicit", "Field"):
        path = HERE / (kind+".xum")
        args = opts + (["--library-root", lib] if kind == "Field" else [])
        notice = kind == "Field" and params != (8, 3, 3)

        def run(*cmd):
            p = subprocess.run([exe, *cmd, *args], cwd=work, capture_output=True,
                               text=True, timeout=60)
            lines = p.stderr.splitlines()
            require(p.returncode == 0 and len(lines) == int(notice) and all(
                "NOTICE N_UNVERIFIED_PARAMS: std.bits.select_range " in s for s in lines), lines)
            return p.stdout

        events = run(HERE / "Cold.xum", "--lib", path, "--events", "events",
                     "--known-bits", "--batch-size", "64")
        samples = list(map(json.loads, events.splitlines()))
        require(samples.pop() == dict(checked=0, engine="interpreter", events=len(rows),
                                      status="ok"), "events incomplete")
        ref = [(decode(r["after"]["value"], n), decode(r["after"]["valid"], 1))
               for r in samples]
        loss = dict(interpreter=check(rows, ref, kind == "Field"))
        area = {}
        for fmt, reader in FORMATS.items():
            src = "dut." + fmt
            (work / src).write_text(run(path, "--emit", fmt))
            call(work, "yosys", "-q", "-p",
                 f"{reader} {src}; hierarchy -check -top Field; proc; check -assert; "
                 "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
                 "write_verilog -noattr mapped.v; write_json net.json")
            module = json.loads((work / "net.json").read_text())["modules"]["Field"]
            area[fmt] = logic(module)
            require(area[fmt]["flops"] == 0, area)
            for design in (src if fmt in ("v", "sv") else "raw.v", "mapped.v"):
                observed = [tuple(line.split()) for line in simulate(work, design, "Field")]
                loss[fmt + (".mapped" if design == "mapped.v" else "")] = check(
                    rows, observed, kind == "Field")
                if design != "mapped.v" and fmt in ("v", "sv"):
                    require(observed == ref, (kind, params, fmt, "raw RTL differs"))
        stats[kind] = dict(extra_unknown_rows=loss, area=area)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=HERE/"lib")
    args = parser.parse_args()
    result = {}
    with TemporaryDirectory() as tmp:
        for params in POINTS:
            result["/".join(map(str, params))] = verify(
                Path(tmp), args.compiler.resolve(), args.library_root.resolve(), params)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
