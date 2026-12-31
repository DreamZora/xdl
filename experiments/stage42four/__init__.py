"""Isolated, settled-edge probes for the stage 39a word-level read_new circuits."""

from itertools import product
from pathlib import Path

from ..evidence import read_json
from ..stage36c import require
from ..stage36d.replay import four_source
from ..stage39four import expected

HERE = Path(__file__).resolve().parent
CASES = tuple(product(("rising", "falling"), ("mask", "whole"), (3, 4)))
BUILDS = {"default": "Base.il", "word": "Trial.il"}


def original_inputs():
    revision = "7303cc01418bef19658a61ed8435ff57622b91df3a4bf2bc7039241c8a323726"
    return read_json(revision, "experiments/stage39four/results.json")


def source(mode, writes):
    text = four_source(mode)
    return text if writes == "mask" else text.replace("wdata, we, mask)", "wdata, we)")


def stimuli(mode, writes, depth):
    """A fresh simulator per group. Only one pin is deliberately unknown at a time."""
    active, idle = "10" if mode == "rising" else "01"

    def row(ra="00", re="1", wa="00", we="0", data="0000", mask="1111", rst=idle):
        return (rst, re, ra, we, wa, data, mask)

    addresses = ["00", "01", "10", "11"][:depth]
    last = addresses[-1]
    yield "startup", [row(last), row(last, wa=last, we="1", data="1010", mask="0101"),
                      row(re="0"), row(last, wa="01"), row(rst=active), row(last)]
    seed = [row(rst=active)] + [row(a, wa=a, we="1", data=d) for a, d in
                                zip(addresses, ("1111", "1100", "1010", "1001"))] + [row()]
    # All locations now hold known words. Change the bus while the read port is held,
    # then scan with a different write address to see stored Z without lane logic.
    scan = [row(a, wa="01" if a == "00" else "00") for a in addresses]
    tail = [row(last, re="0", wa="01", data="0011"), row("01", re="0")] + scan
    yield "hold", seed + [row(re="0", we="1", data="0101"), row(last, re="0"),
                          row(last, we="1", data="0110"), row("11", wa="11", we="1")] + scan
    yield "reset", seed + [row(rst=active, we="1", re="0"), row(re="0"), row(),
                           row(last, rst=active, wa=last, we="1"), row(last)] + scan
    for x in "xz":
        probes = {
            "re": row(re=x, we="1"),
            "we": row(we=x, data="1010"),
            "ra": row(x+"0"),
            "wa": row(wa=x+"0", we="1"),
            "rst": row(rst=x),
            "rst_write": row(rst=x, we="1"),
            "data": row(we="1", data=x+"0"+x+"1"),
        }
        if writes == "mask":
            probes["mask"] = row(we="1", data="1001", mask=x+"01"+x)
        for pin, probe in probes.items():
            yield pin+"-"+x, seed + [probe] + tail


def vectors(mode, writes, depth):
    """Return stimuli, raw oracle and alternate feedback-only oracle in sampling order."""
    rows, raw, ff = {}, {}, {}
    for group, pins in stimuli(mode, writes, depth):
        rows[group] = "".join("".join(p)+"\n" for p in pins)
        ref = list(expected(mode, writes, 4, depth, pins))
        raw[group] = "".join(pre+post for _, pre, post, _, _ in ref)
        ff[group] = "".join(pre+post for _, _, _, pre, post in ref)
    return rows, raw, ff


def differences(want, got):
    """Encode each deviation as 1-based cycle, phase, expected bits and actual bits."""
    require(len(want) == len(got) and len(got) % 8 == 0 and set(got) <= set("01xz"),
            "malformed or incomplete trace")
    return [[i//8+1, "before" if i % 8 == 0 else "after", want[i:i+4], got[i:i+4]]
            for i in range(0, len(got), 4) if want[i:i+4] != got[i:i+4]]
