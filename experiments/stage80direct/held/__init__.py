"""Recheck the sealed exposure-head task without modifying its oracle or stimuli."""
import json
from pathlib import Path

from ...stage78lang.replay import digest, require
from ...stage80pre import judge

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "held"
SEALED = judge.BASE.parent
MANIFEST = "9541fbd89387bcebcdd385f7efd5a73e47b96671e3b2a020e78f5d3395f6ac98"
FIRST = {
    "select": "25b04ae3054de3f1d830524e6d164f766d9a693329ab41155140b158398a16cd",
    "decode": "d18f1773d1184969213d133ce9f6e67466e9a7af1d25d98854e89d4992544086",
}
INPUTS = dict(clk=1, rst=1, load=1, lamp_page=1, band_page=1, lamp_slot=1, band_slot=1,
              fire=1, currents=32, durations=24)
ROWS = list(judge.vectors())
ORACLE = list(judge.oracle(ROWS))
EDGES = [i for i, v in enumerate(ROWS) if v["clk"] and (not i or not ROWS[i-1]["clk"])]


def drafts():
    manifest = SEALED/"SHA256SUMS"
    require(digest(manifest) == MANIFEST, "changed seal")
    for entry in manifest.read_text().splitlines():
        sha, name = entry.split()
        require(digest(SEALED/name) == sha, name)
    base = judge.BASE.read_text()
    sources = {"explicit": base}
    for variant, sha in FIRST.items():
        path = HERE/variant/judge.BASE.name
        require(digest(path) == sha, variant)
        start, end = f"        // {variant} begin\n", f"        // {variant} end\n"
        before, after = base.split(start)[0], base.split(end)[1]
        text = path.read_text()
        require(text.split(start)[0] == "import std.coding as C\n\n"+before
                and text.split(end)[1] == after, variant)
        sources[variant] = text
    return sources


def bits(pin, width):
    v, k = pin["value"], pin["known"]
    require(type(k) is int and type(v) is int and 0 <= k < 1 << width
            and v >= 0 and not v & ~k, pin)
    return "".join("x" if not k & 1 << i else str((v >> i) & 1)
                   for i in reversed(range(width)))


def compare(log, fault):
    """Validate the exact count, port order, four-state values and both first differences."""
    first = dict(cold=None, reset=None)
    for i, (ref, line) in enumerate(zip(ORACLE, log.splitlines(), strict=True), 1):
        phase = "cold" if i < 6 else "reset"
        for name, val in zip(judge.WIDTH, line.split(), strict=True):
            w = judge.WIDTH[name]
            require(len(val) == w and not set(val)-set("01x"), (i, name, val))
            want = bits(ref[name], w)
            if val != want and first[phase] is None:
                first[phase] = [i, name, want, val]
    if fault == "normal":
        matched = not any(first.values())
    else:
        start, known, pin = judge.FIRST[fault]
        matched = ((first["cold"] or first["reset"] or [])[:2] == [start, pin]
                   and (first["reset"] or [])[:2] == [known, pin])
    return dict(**first, matched=matched)


def software(events, orc):
    records = [json.loads(row) for row in events.splitlines()]
    summary = records.pop()
    require(summary == dict(status="ok", events=len(ROWS), checked=0, engine="interpreter")
            and len(records) == len(ROWS), summary)
    lines = []
    for i, row in enumerate(records, 1):
        require(row["event"] == i and row["after"].keys() == judge.WIDTH.keys(), row)
        lines.append(" ".join(bits(row["after"][p], w) for p, w in judge.WIDTH.items()))
    edge = [json.loads(row) for row in orc.splitlines()]
    require(edge.pop() == dict(status="ok", samples=len(EDGES), checked=0, engine="orc"), "ORC")
    for i, (row, n) in enumerate(zip(edge, EDGES, strict=True), 1):
        pins = records[n]["after"]
        require(row["sample"] == i and all(pins[p]["known"] == (1 << w) - 1
                for p, w in judge.WIDTH.items()) and row["after"] ==
                {p: x["value"] for p, x in pins.items()}, row)
    return "\n".join(lines)+"\n"
