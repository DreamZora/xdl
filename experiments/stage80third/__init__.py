"""Sealed application stimuli and binary truth functions, independent of XDL."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
FROZEN = {
    "checked/XMux.xdl": "0b143726e35baa4d7cd97a9127565b1da1563547fda6431c47395df434e7f026",
    "checked/XOneHotDecode.xdl": "56816e90805b033d3d5bbaf178140960d9465555222cfce95dcec746e7ac42b6",
    "checked/select.xdl": "2226cb62391c4f9ae74e2001305128702d0c5eb089c8f42793a0a43d4530290c",
    "dual/IndexValid.xdl": "c3bc71c4c711bd9ff417976aad5c17e44884aa29f90460dbf7ca3f24b825a823",
}


def binary(value, width=11):
    if not 0 <= value < (1 << width):
        raise ValueError(value)
    return format(value, f"0{width}b")


def pad(bits):
    words = [int(bits[p:p+11], 2) for p in range(44, -1, -11)]
    measured, sample, fixture = int(bits[55:66], 2), bits[66], int(bits[67:], 2)
    if fixture >= len(words):
        return binary(measured) + "0"
    return binary(measured ^ words[fixture]) + sample


def alarm(bits):
    pending, enabled, sensor = int(bits[:11], 2), int(bits[11:22], 2), int(bits[22:], 2)
    if sensor > 10:
        return binary(pending) + "1"
    if (enabled >> sensor) & 1:
        pending |= 1 << sensor
    return binary(pending) + "0"


def consensus(model, bits):
    values = [model("".join(row)) for row in product(*("01" if c == "x" else c for c in bits))]
    return "".join(c[0] if len(set(c)) == 1 else "x" for c in zip(*values, strict=True))


@dataclass(frozen=True)
class Task:
    name: str
    n: int
    inputs: dict
    outputs: dict
    payloads: tuple
    model: object
    faults: dict

    @property
    def key(self):
        return self.name

    def rows(self):
        nbits = (self.n - 1).bit_length()
        for payload in self.payloads:
            for address in product("01x", repeat=nbits):
                bits = payload + "".join(address)
                if len(bits) != sum(self.inputs.values()):
                    raise ValueError(bits)
                yield bits, consensus(self.model, bits)


WORDS = "".join(binary(x) for x in (0x7ff, 0x33c, 0x400, 0x015, 0))
PADS = Task(
    "PadCheck", 5, dict(reference=55, sensed=11, strobe=1, fixture=3),
    dict(delta=11, compared=1),
    (WORDS + binary(0x4b) + "1", "0"*66 + "1", "1"*67,
     WORDS + binary(0x15) + "0", "x"+WORDS[1:54]+"x" + "0"*11 + "1",
     WORDS + "x"+"1"*10 + "x"), pad,
    dict(swap=("let patterns = reference",
               "let patterns = cat(slice(reference, 10, 0), cat(slice(reference, 43, 11), slice(reference, 54, 44)))",
               1, "delta", 0x4b, 0x7b4),
         accept=("strobe & supported", "strobe & 1", 6, "compared", 0, 1),
         zero=("strobe & supported", "strobe & (pattern != 0)", 1, "compared", 1, 0)),
)
ALARMS = Task(
    "AlarmBank", 11, dict(pending=11, enabled=11, sensor=4),
    dict(updated=11, illegal=1),
    (binary(0x10) + binary(0x423), binary(0) + binary(0x7ff), binary(0x375) + binary(0),
     binary(0x7ff) + binary(0x7ff), "x"+"0"*10 + "1"*10+"x", "1"*10+"x" + "x"+"0"*10),
    alarm,
    dict(shift=("hot & enabled", "cat(slice(hot, 9, 0), bit_at(hot, 10)) & enabled",
                1, "updated", 0x11, 0x12),
         accept=("!supported", "supported & 0", 12, "illegal", 1, 0),
         masked=("!supported", "raised == 0", 3, "illegal", 0, 1)),
)
TASKS = (PADS, ALARMS)
