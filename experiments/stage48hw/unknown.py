"""Observe every 0/1/x pattern before enabling writes to an uninitialized RAM."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage6a.oracle import _check
from ..stage7a.runner import check_ports, invoke, success
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT, run, write_dut, yosys_read
from . import shifts
from .runner import FORMATS, HERE


INPUTS = dict(clk=1, rst=1, enable=1, seed=1, data_in=3, data_mask=3, distance=4, distance_mask=4)
OUTPUTS = dict(left=3, logical_right=3, signed_right=3, doubled=6, sign_word=3, fixed_right=3)


def masks(w):
    for mask in range(2 ** w):
        for value in range(2 ** w):
            if value & mask == value:
                yield value, mask


def events():
    # Reconstruct the probed pair after each event as value / bit-validity.
    for (x, m), (k, n) in product(masks(3), masks(4)):
        yield dict(zip(INPUTS, (0, 0, 0, 1, x, m, k, n), strict=True)), (x, m, k, n)
    # Outputs with no mask expose the stored bit. Try a disabled write, then a
    # real write, a reset-blocked one and a final change to the opposite bit.
    bit = None
    for rst, enable, seed in [(0, 0, 1), (0, 1, 1), (1, 1, 0), (0, 1, 0)]:
        for clk in (0, 1):
            if clk and enable and not rst:
                bit = seed
            pins = dict(zip(INPUTS, (clk, rst, enable, seed, 0, 0, 0, 0), strict=True))
            yield pins, (0, 0, 0, 0) if bit is None else (7 * bit, 7, 15 * bit, 15)


def oracle(x, m, k, n):
    """Unknown bits are independent, as with a ternary mux. Intersect all completions."""
    rows = []
    for word, distance in product(range(8), range(16)):
        if word & m == x and distance & n == k:
            rows.append((*shifts(word, 3, distance), word * 9, 7 if word >= 4 else 0,
                         shifts(word, 3, 1)[2]))
    trace = {}
    for (pin, width), values in zip(OUTPUTS.items(), zip(*rows, strict=True), strict=True):
        ones, possible = 2 ** width - 1, 0
        for value in values:
            ones &= value
            possible |= value
        trace[pin] = dict(known=(2 ** width - 1) ^ (ones ^ possible), value=ones)
    return trace


def word(row):
    def binary(pin, width):
        value, mask = row[pin]["value"], row[pin]["known"]
        return "".join(str(value >> i & 1) if mask >> i & 1 else "x" for i in reversed(range(width)))
    return " ".join(binary(pin, width) for pin, width in OUTPUTS.items())


def replay(work, target, text, expected):
    if target in ("v", "sv"):
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        original = "dut." + target
    else:
        (work/"dut.il").write_text(text)
        read, original = "read_rtlil dut.il", "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Unknown; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v; synth -flatten -noabc -top Unknown; check -assert; "
        "scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    hashes = {}
    for stage, source in (("raw", original), ("mapped", "mapped.v")):
        module = json.loads((work/(stage + ".json")).read_bytes())["modules"]["Unknown"]
        check_ports(module, INPUTS, OUTPUTS)
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "bench.sv")
        trace = run(work, "vvp", "sim")
        for i, (want, got) in enumerate(zip(expected, trace.splitlines(), strict=True), 1):
            require(got == want, f"{target} {stage} event {i}: expected {want}, got {got}")
        hashes[stage] = sha256(trace.encode()).hexdigest()
    return hashes


def verify(compiler, baseline, quick):
    pins, pairs = zip(*events(), strict=True)
    expected = [oracle(*pair) for pair in pairs]
    binary = [word(row) for row in expected]
    result = dict(events=len(pins), x_bits=sum(line.count("x") for line in binary),
                  trace=sha256(("\n".join(binary)+"\n").encode()).hexdigest(), designs={})
    for design, exe, folder in (("candidate", compiler, HERE), ("explicit", baseline, HERE/"library")):
        with TemporaryDirectory(prefix="xumi-unknown-") as tmp:
            work = Path(tmp)
            (work/"Unknown.xum").write_bytes((ROOT/folder/"Unknown.xum").read_bytes())
            (work/"bench.sv").write_bytes((ROOT/HERE/"bench.sv").read_bytes())
            (work/"events.hex").write_text("".join(" ".join(f"{v:x}" for v in p.values()) + "\n"
                                                   for p in pins))
            (work/"events.jsonl").write_text("".join(json.dumps(dict(inputs=p)) + "\n" for p in pins))
            cmd = [exe, "Unknown.xum"]
            trace = success(invoke(work, cmd, "--events", "events.jsonl", "--known-bits"))
            *rows, last = trace.splitlines()
            _check(last, dict(events=len(pins), checked=0, engine="interpreter", status="ok"), "end")
            for i, (line, after) in enumerate(zip(rows, expected, strict=True), 1):
                _check(line, dict(event=i, after=after), f"{design} event {i} {pairs[i-1]}")
            hw = {}
            if not quick:
                for target in FORMATS:
                    text = success(invoke(work, cmd, "--emit", target))
                    hw[target] = replay(work, target, text, binary)
            result["designs"][design] = dict(source=digest(work/"Unknown.xum"),
                                             interpreter=sha256(trace.encode()).hexdigest(), hw=hw)
    return result
