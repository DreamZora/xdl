"""Four-state checks for the narrowing module, independent of the arithmetic model."""
from hashlib import sha256
from itertools import product
import json
from random import Random

from ..stage6a.oracle import _check
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import run
from . import HERE


def patterns(w):
    if w <= 5:
        return ["".join(p) for p in product("01xz", repeat=w)]
    if w <= 9:
        return ["".join(p) for p in product("01x", repeat=w)] + ["z"*w, "0z1" + "0"*(w-3)]
    rng = Random(w)
    rows = ["x"*w, "z"*w, "0" + "x"*(w-2) + "1", "1" + "x"*(w-2) + "0"]
    for i in range(w):
        for k in "01":
            rows.append(k*i + "x" + k*(w-1-i))
    for _ in range(256):
        rows.append("".join(rng.choices("01xz", k=w)))
    return rows


def reference(word, n):
    """Decide from the set of known signs, then merge equal bits of ambiguous choices."""
    high, tail = word[:len(word)-n+1], word[-n:]
    if "0" in high and "1" in high:
        clipped = "1"
    elif set(high) <= {"0", "1"}:
        clipped = "0"
    else:
        clipped = "x"
    sign = word[0]
    bound = sign + {"0": "1", "1": "0"}.get(sign, "x") * (n-1)
    mixed = "".join(a if a == b else "x" for a, b in zip(bound, tail, strict=True))
    return dict(low_bits=tail, saturated={"1": bound, "0": tail, "x": mixed}[clipped], clipped=clipped)


def masks(word):
    return dict(known=int("".join("1" if c in "01" else "0" for c in word), 2),
                value=int(word.replace("x", "0").replace("z", "0"), 2))


def events(work, binary, w, n, words, *, mutant=False):
    # The Xumi simulator has no Z driver. A never-written RAM supplies unknowns.
    (work / "Probe.xdl").write_bytes((HERE / "Probe.xum").read_bytes())
    with (work / "events.jsonl").open("w") as stream:
        for word in words:
            m = masks(word)
            inputs = dict(clk=0, rst=0, store=0, bits_in=m["value"], holes=m["known"] ^ ((1 << w)-1))
            stream.write(json.dumps(dict(inputs=inputs)) + "\n")
    cmd = [binary, "Probe.xdl", "--lib", "XNarrow.xdl", "-P", f"W={w}", "-P", f"N={n}"]
    lines = success(invoke(work, cmd, "--events", "events.jsonl", "--known-bits",
                           "--batch-size", "64", timeout=60)).splitlines()
    _check(lines.pop(), dict(checked=0, events=len(words), engine="interpreter", status="ok"), "end")
    for i, (word, line) in enumerate(zip(words, lines, strict=True), 1):
        expected = reference(word, n)
        if mutant:
            if word != "0x10" or expected["clipped"] != "1":
                raise ValueError("broken adjacent-bit counterexample")
            expected.update(clipped="x", saturated="xx")
        after = {k: masks(v) for k, v in expected.items()}
        _check(line, dict(event=i, after=dict(observed=masks(word), **after)), f"{word} event {i}")


def write_bench(work, w, n, words):
    """Reuse the four independent builds made by stage13.hardware.replay."""
    (work / "inputs.mem").write_text("\n".join(words) + "\n")
    (work / "probe.v").write_text(f"""module probe;
    reg [{w-1}:0] data_in;
    reg [{w-1}:0] vectors [0:{len(words)-1}];
    wire [{n-1}:0] low_bits, saturated;
    wire clipped;
    integer i;
    XNarrow dut(.data_in(data_in), .low_bits(low_bits), .saturated(saturated), .clipped(clipped));
    initial begin
        $readmemb("inputs.mem", vectors);
        for (i = 0; i < {len(words)}; i = i + 1) begin
            data_in = vectors[i]; #1;
            $display("%b %b %b", low_bits, saturated, clipped);
        end
    end
endmodule
""")
    return [" ".join(reference(word, n).values()) for word in words]


def check_trace(work, source, words, expected):
    language = "-g2012" if source.endswith(".sv") else "-g2001"
    run(work, "iverilog", language, "-s", "probe", "-o", "unknown", source, "probe.v")
    data = run(work, "vvp", "unknown")
    for i, (word, got, want) in enumerate(zip(words, data.splitlines(), expected, strict=True), 1):
        if got != want:
            raise ValueError(f"{source} vector {i} {word}: got {got}, expected {want}")
    return sha256(data.encode()).hexdigest()
