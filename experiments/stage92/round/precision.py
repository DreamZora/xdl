"""Compare known outputs and every definitive bit on partial inputs."""

from fractions import Fraction
from itertools import product
import json
import random

from experiments.narrow_fix.levels import masks
from experiments.stage13.hardware import logic
from experiments.stage78lang.replay import bench, call, fingerprint, require

from . import FORMATS, HERE
from .projects import execute

POINTS = [(2, 1, 1), (3, 1, 2), (6, 1, 5), (6, 3, 3), (6, 5, 2), (10, 3, 7),
          (10, 3, 8), (34, 8, 8), (65, 1, 64), (129, 64, 32)]


def expected(value, w, f, n):
    signed = value - (1 << w) if value >= 1 << (w - 1) else value
    r = w - f + 1
    precise = Fraction(signed, 1 << f)
    result = round(precise)
    lower = -(1 << (n - 1))
    saturated = max(lower, min(-lower - 1, result))
    return (f"{result % (1 << r):0{r}b}{int(precise != result)}"
            f"{saturated % (1 << n):0{n}b}{int(saturated != result)}")


def common(word, f, n):
    """Exact bits common to every possible binary completion."""
    variants = [int(word.replace("x", "0"), 2)]
    for i, char in enumerate(reversed(word)):
        if char == "x":
            variants += [v | (1 << i) for v in variants]
    strings = [expected(v, len(word), f, n) for v in variants]
    return "".join(bits[0] if len(set(bits)) == 1 else "x" for bits in zip(*strings, strict=True))


def words(w, f, n):
    if w <= 6:
        return ["".join(v) for v in product("01x", repeat=w)]
    rng = random.Random(913)
    values = set(range(1 << w)) if w <= 10 else {rng.getrandbits(w) for _ in range(100)}
    for sign in (-1, 1):
        for center in (0, 1, 1 << (n - 1), 1 << (w - f - 1)):
            for offset in (-1, 0, 1):
                for extra in ((1 << (f - 1)) - 1, 1 << (f - 1), (1 << (f - 1)) + 1, 0):
                    values.add(sign * (((center + offset) << f) + extra) % (1 << w))
    binary = [f"{value:0{w}b}" for value in sorted(values)]
    mixed = []
    for word in binary:
        for index in (0, w - f, w - 1):
            mixed.append(word[:index] + "x" + word[index + 1:])
    return list(dict.fromkeys(binary + mixed))


def bits(field, width):
    value, known = field["value"], field["known"]
    require(0 <= known < 1 << width and value == (value & known), field)
    return "".join(("1" if value >> i & 1 else "0") if known >> i & 1 else "x"
                   for i in reversed(range(width)))


def interpret(work, cmd, outputs, samples, notices):
    with (work / "stim.jsonl").open("w") as stream:
        for word in samples:
            pattern = masks(word)
            drive = dict(clk=0, rst=0, store=0, payload=pattern["value"],
                         holes=(1 << len(word)) - 1 - pattern["known"])
            stream.write(json.dumps(dict(inputs=drive)) + "\n")
    log = execute(work, cmd, "--events", "stim.jsonl", "--known-bits", "--batch-size", "128",
                  notices=notices)
    *records, trailer = [json.loads(line) for line in log.splitlines()]
    require(trailer == dict(checked=0, engine="interpreter", events=len(samples), status="ok"), trailer)
    trace = []
    for event, (row, word) in enumerate(zip(records, samples, strict=True), 1):
        pins = row["after"]
        require(row["event"] == event and pins.pop("observed") == masks(word)
                and pins.keys() == outputs.keys(), (event, row))
        trace.append("".join(bits(pins[k], width) for k, width in outputs.items()))
    return trace


def losses(samples, expected_bits, actual, outputs):
    """Partial inputs may cause conservative loss. Never accept an incorrect known bit."""
    missing = dict.fromkeys(outputs, 0)
    example = {}
    for word, ideal, got in zip(samples, expected_bits, actual, strict=True):
        require(len(ideal) == len(got) and set(got) <= set("01x"), got)
        if ideal == got:
            continue
        require("x" in word and all(a == b or b == "x" for a, b in zip(ideal, got, strict=True)),
                (word, ideal, got))
        offset = 0
        for signal, width in outputs.items():
            area = slice(offset, offset + width)
            if ideal[area] != got[area]:
                missing[signal] += 1
                example.setdefault(signal, [word, ideal[area], got[area]])
            offset += width
    return dict(missing=missing, first=example, digest=fingerprint(actual))


def expected_notices(w, f, n):
    notices = []
    if (w, f) not in ((10, 3), (34, 8)):
        notices.append("std.numeric.XRoundEven")
    if (w-f+1, n) not in ((9, 8), (13, 8)):
        notices.append("std.numeric.XNarrow")
    return notices


def exercise(work, exe, root, w, f, n):
    work.mkdir()
    outputs = dict(rounded=w-f+1, inexact=1, limited=n, clipped=1)
    notices = expected_notices(w, f, n)
    flags = ["--library-root", root, "-P", f"W={w}", "-P", f"F={f}", "-P", f"N={n}"]
    pair = HERE / "Pair.xdl"
    samples = words(w, f, n)
    ideals = [common(word, f, n) for word in samples]
    observed = interpret(work, [exe, HERE / "Probe.xdl", "--lib", pair, *flags],
                         outputs, samples, notices)
    profiles = {}
    paths = {}

    def record(path, trace):
        score = losses(samples, ideals, trace, outputs)
        key = score.pop("digest")
        profiles[key] = score
        paths[path] = key

    record("interpreter", observed)
    (work / "bench.v").write_text(bench(dict(data_in=w), outputs, "Pair", len(samples)))
    (work / "rows.txt").write_text("\n".join(samples) + "\n")
    costs = {}
    for fmt, reader in FORMATS.items():
        design = "dut." + fmt
        text = execute(work, [exe, pair, *flags], "--emit", fmt, notices=notices)
        (work / design).write_text(text)
        call(work, "yosys", "-q", "-p",
             f"{reader} {design}; hierarchy -check -top Pair; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json flat.json; write_verilog -noattr flat.v")
        costs[fmt] = logic(json.loads((work / "flat.json").read_bytes())["modules"]["Pair"])
        for stage, source in (("raw", design if fmt in ("sv", "v") else "raw.v"), ("flat", "flat.v")):
            call(work, "iverilog", "-g2012" if source.endswith(".sv") else "-g2001",
                 "-s", "bench", "-o", "sim", source, "bench.v")
            record(fmt + "-" + stage, ["".join(line.split()) for line in
                                       call(work, "vvp", "sim").splitlines()])
    return dict(params=[w, f, n], inputs=fingerprint(samples), known=sum("x" not in word for word in samples),
                count=len(samples), expected=fingerprint(ideals), paths=paths, profiles=profiles, cost=costs)
