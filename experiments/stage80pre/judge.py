"""Frozen exposure head stimuli, independent completion oracle and replay."""
import argparse
import json
import subprocess
import tempfile
from itertools import product
from pathlib import Path

BASE = Path(__file__).with_name("Exposure.xdl")
WIDTH = dict(preview_ma=8, preview_us=8, lamp_lines=4, band_lines=3, reject=1)
FAULTS = {
    "lamp_swap": ("let amps = currents",
                  "let amps = cat(slice(currents, 31, 16), "
                  "cat(slice(currents, 7, 0), slice(currents, 15, 8)))"),
    "band_swap": ("let times = durations",
                  "let times = cat(slice(durations, 15, 8), "
                  "cat(slice(durations, 23, 16), slice(durations, 7, 0)))"),
    "hole": ("drive preview_us = us",
             "drive preview_us = band == 3 ? slice(times, 23, 16) : us"),
    "lamp_rotate": ("pulse ? lamps : 0",
                    "pulse ? cat(slice(lamps, 2, 0), bit_at(lamps, 3)) : 0"),
    "band_rotate": ("pulse ? bands : 0",
                    "pulse ? cat(slice(bands, 1, 0), bit_at(bands, 2)) : 0"),
    "bypass": ("let pulse = fire & ok", "let pulse = fire"),
    "lost_hold": ("next bp = load ? band_page : bp", "next bp = band_page"),
}


# First differing event and output over the full trace, then after reset.
FIRST = {
    "lamp_swap": (1, 6, "preview_ma"),
    "band_swap": (1, 6, "preview_us"),
    "hole": (5, 21, "preview_us"),
    "lamp_rotate": (1, 6, "lamp_lines"),
    "band_rotate": (1, 6, "band_lines"),
    "bypass": (21, 21, "lamp_lines"),
    "lost_hold": (10, 10, "preview_us"),
}


def vectors():
    def row(clk, lp, bp, ls, bs, fire, load=0, rst=0,
            currents=0xBA3D7C91, durations=0x85E627):
        return dict(clk=clk, rst=rst, load=load, lamp_page=lp, band_page=bp,
                    lamp_slot=ls, band_slot=bs, fire=fire, currents=currents,
                    durations=durations)

    # Hold the clock low while both page bits are uninitialised.
    for ls, bs in product(range(2), repeat=2):
        yield row(0, 1, 1, ls, bs, 1, currents=0x56A3, durations=0xC73A)
    yield row(0, 1, 1, 0, 1, 0, currents=0x00580023, durations=0x73001C)
    yield row(1, 1, 1, 0, 1, 1, 1, 1)
    for lp, bp in product(range(2), repeat=2):
        yield row(0, lp, bp, 1, 0, 1, 1)
        yield row(1, lp, bp, 1, 0, 1, 1)
        for ls, bs in product(range(2), repeat=2):
            yield row(0, 1-lp, 1-bp, ls, bs, 1)
            yield row(1, 1-lp, 1-bp, ls, bs, 0, currents=0xFF018000,
                      durations=0x00FF80)
    yield row(0, 1, 1, 0, 1, 1, 1, 1)
    yield row(1, 1, 1, 0, 1, 1, 1, 1)


def concrete(v, lp, bp):
    """One physical configuration. Treat tables as indexed sequences."""
    lamp = 2*lp + v["lamp_slot"]
    band = 2*bp + v["band_slot"]
    ma = v["currents"].to_bytes(4, "little")[lamp]
    us = (v["durations"].to_bytes(3, "little") + b"\0")[band]
    emit = v["fire"] and band < 3
    return dict(preview_ma=ma, preview_us=us, lamp_lines=2**lamp if emit else 0,
                band_lines=2**band if emit else 0, reject=int(v["fire"] and band == 3))


def oracle(rows):
    pages = list(product(range(2), repeat=2))
    clk = 0
    for v in rows:
        if v["clk"] and not clk:
            if v["rst"]:
                pages = [(0, 0)]
            elif v["load"]:
                pages = [(v["lamp_page"], v["band_page"])]
        clk = v["clk"]
        possibilities = [concrete(v, *pair) for pair in pages]
        outputs = {}
        for name, width in WIDTH.items():
            common = (1 << width) - 1
            first = possibilities[0][name]
            for p in possibilities[1:]:
                common &= ~(first ^ p[name])
            outputs[name] = {"known": common, "value": first & common}
        yield outputs


def inject(source, fault):
    match, replacement = FAULTS[fault]
    if source.count(match) != 1:
        raise ValueError(f"{fault}: expected one occurrence of {match!r}")
    return source.replace(match, replacement)


def replay(cmd, rows, expected):
    stdin = "".join(json.dumps({"inputs": row}) + "\n" for row in rows)
    proc = subprocess.run([*cmd, "--events", "-", "--known-bits"], input=stdin,
                          text=True, stdout=subprocess.PIPE, timeout=15, check=True)
    trace = [json.loads(line) for line in proc.stdout.splitlines()]
    if trace.pop() != dict(checked=0, engine="interpreter", events=len(rows), status="ok"):
        raise ValueError("unexpected event summary")
    first = known = None
    for index, (ref, actual) in enumerate(zip(expected, trace, strict=True), 1):
        if actual["event"] != index or set(actual["after"]) != set(WIDTH):
            raise ValueError(f"malformed event {index}")
        for port, width in WIDTH.items():
            got = actual["after"][port]
            if set(got) != {"known", "value"} or not all(
                    type(x) is int and 0 <= x < 2**width for x in got.values()):
                raise ValueError(f"malformed {port} at event {index}")
            if got != ref[port]:
                mismatch = (index, port, ref[port], got)
                if first is None:
                    first = mismatch
                if index >= 6 and known is None:
                    known = mismatch
    return first, known


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xdl")
    parser.add_argument("--source", type=Path, default=BASE)
    parser.add_argument("--library", action="append", default=[])
    args = parser.parse_args()
    libs = [item for binding in args.library for item in ("--library", binding)]
    rows = list(vectors())
    expected = list(oracle(rows))
    diff, _ = replay([args.compiler, args.source, *libs], rows, expected)
    if diff:
        raise ValueError(f"first difference: {diff}")
    print(f"{len(rows)} events agree")
    with tempfile.TemporaryDirectory() as tmp:
        mutated = Path(tmp) / BASE.name
        for fault in FAULTS:
            mutated.write_text(inject(args.source.read_text(), fault))
            first, known = replay([args.compiler, mutated, *libs], rows, expected)
            start, reset, port = FIRST[fault]
            if not known or first[:2] != (start, port) or known[:2] != (reset, port):
                raise ValueError(f"{fault}: unexpected first differences {first}, {known}")
            print(fault, first, known)


if __name__ == "__main__":
    main()
