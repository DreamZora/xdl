"""Check each coordinate and each returned bit against every possible address."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...narrow_fix.levels import masks
from ...stage78lang.replay import bench, call, require
from ...stage92.mask.replay import FORMATS, simulate
from ...stage95.range.__main__ import decode

HERE = Path(__file__).resolve().parent
SHAPES = [(1, 1, 1), (1, 3, 1), (3, 1, 1), (2, 3, 1), (4, 2, 2), (3, 5, 2), (5, 3, 2)]
DESIGNS = {
    "mux": HERE.parent / "pick_2d.xum",
    "range": HERE.parent / "range/pick_2d.xum",
    "explicit": HERE.parent / "explicit/pick_2d.xum",
}


def completions(word):
    for bits in product(*("01" if b == "x" else b for b in word)):
        yield int("".join(bits), 2)


def expected(rows, cols, width, words, row, col):
    # Unselected data cannot affect the answer. An X in a selected bit accounts
    # for both its completions without enumerating every other data bit.
    cells = [words[i-width:i] for i in range(len(words), 0, -width)]
    readings = []
    for y, x in product(completions(row), completions(col)):
        if y < rows and x < cols:
            readings.append(cells[y * cols + x] + "1")
        else:
            readings.append("0" * (width + 1))
    bits = "".join(options[0] if len(set(options)) == 1 else "x" for options in zip(*readings))
    return bits[:-1], bits[-1]


def ternary(n):
    return map("".join, product("01x", repeat=n))


def patterns(size):
    if size <= 6:
        return ternary(size)
    return ["0" * size, "1" * size, "x" * size,
            ("1001110" * size)[:size], ("x011x01" * size)[:size]]


def event(words, row, col):
    pins = dict(clk=0, rst=0)
    for pin, pattern in zip(("words", "row", "col"), (words, row, col)):
        pair = masks(pattern)
        pins[pin] = pair["value"]
        pins[pin + "_x"] = ((1 << len(pattern)) - 1) ^ pair["known"]
    return json.dumps(dict(inputs=pins)) + "\n"


def compare(rows, observed, first, route):
    extra = Counter()
    for (inputs, answer), pair in zip(rows, observed, strict=True):
        for pin, want, actual in zip(("value", "valid"), answer, pair, strict=True):
            if want == actual:
                continue
            # Every wrong known bit and every error on known inputs is fatal.
            require("x" in "".join(inputs) and all(a == b or b == "x"
                    for a, b in zip(want, actual, strict=True)), (inputs, pin, want, actual))
            extra[pin] += 1
            first.setdefault(pin, dict(path=route, inputs=inputs, expected=want, observed=actual))
    return dict(extra)


def verify(work, exe, root, shape):
    r, c, w = shape
    widths = dict(words=r*c*w, row=max(1, (r-1).bit_length()), col=max(1, (c-1).bit_length()))
    cases = product(patterns(widths["words"]), ternary(widths["row"]), ternary(widths["col"]))
    rows = [(p, expected(r, c, w, *p)) for p in cases]
    (work / "events").write_text("".join(event(*p) for p, _ in rows))
    (work / "rows.txt").write_text("".join("".join(p) + "\n" for p, _ in rows))
    (work / "bench.v").write_text(bench(widths, dict(value=w, valid=1), "pick_2d", len(rows)))
    stats = dict(inputs=len(rows), partial=sum("x" in "".join(p) for p, _ in rows),
                 expected_valid=Counter(ans[1] for _, ans in rows))
    opts = [opt for name, n in zip("RCW", shape) for opt in ("-P", f"{name}={n}")]

    def run(*args):
        p = subprocess.run([exe, *args, "--library-root", root, *opts], cwd=work,
                           capture_output=True, text=True, timeout=90)
        require(p.returncode == 0 and all("NOTICE N_UNVERIFIED_PARAMS: std." in s
                for s in p.stderr.splitlines()), p.stderr[:800])
        return p.stdout

    for name, source in DESIGNS.items():
        events = run(HERE / "probe.xum", "--lib", source, "--events", "events",
                     "--known-bits", "--batch-size", "64")
        records = list(map(json.loads, events.splitlines()))
        require(records.pop() == dict(checked=0, engine="interpreter", events=len(rows),
                                      status="ok"), "incomplete interpreter trace")
        ref = [(decode(t["after"]["value"], w), decode(t["after"]["valid"], 1))
               for t in records]
        first = {}
        extra = {"interpreter": compare(rows, ref, first, "interpreter")}
        for fmt, reader in FORMATS.items():
            src = "dut." + fmt
            (work / src).write_text(run(source, "--emit", fmt))
            call(work, "yosys", "-q", "-p",
                 f"{reader} {src}; hierarchy -check -top pick_2d; proc; check -assert; "
                 "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
                 "write_verilog -noattr mapped.v")
            for design in (src if fmt in ("v", "sv") else "raw.v", "mapped.v"):
                actual = [tuple(line.split()) for line in simulate(work, design, "pick_2d")]
                key = fmt + (".mapped" if design == "mapped.v" else "")
                extra[key] = compare(rows, actual, first, key)
                if design == src:
                    require(ref == actual, (name, shape, fmt, "raw RTL differs"))
        require(name != "mux" or not first, (shape, first))
        stats[name] = dict(extra_unknown_rows=extra, first_loss=first)
    return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=Path("stdlib"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = {"/".join(map(str, shape)): verify(Path(tmp), args.compiler.resolve(),
                                                   args.library_root.resolve(), shape)
                  for shape in SHAPES}
    print(json.dumps(result, indent=2))
