"""Same checked samples for the public CLI, predecoded interpreter and two RTL tools."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from ..hierarchy_probe import rig
from ..orc import measure
from ..stage7a import oracle as pair
from ..stage7c import oracle as uart


FROZEN = {
    "counter": (24578, "dc90680306e0eef68feabb9b6da844012cd24fc16ba4d26372f6b51ada38cfc1"),
    "adder65": (12802, "b26d83057c618016d6265e23acaa10a97588db42acf7c07aef565627cc1fae96"),
    "fifo2": (49154, "7c09000290465fab7a32700f614fefa1a67690beb9730328ea09ed1467ef675e"),
    "pair": (16960, "2020d99539f3d3dfcc15e180ec5a6b7091c1d58f849f9bf1553384bfc3e70c17"),
    "uart": (20485, "61717e3a914d397cc55d0a4a2e2aa74b1e24250ecec518da40ab946b5e919959"),
    "rig": (6152, "a62199474c1d5eca66409c190d197e97aecd171fcd0d7547abeb9cdf5666a1df"),
}


EXTENDED = {
    "pipe": (6464, "d782c7a0386b26d96d3ffcc1e0879d9efaad9816932447cb2bf6d0a9b64c0ef7"),
    "round_robin": (4104, "6a3521156cedc27b8c99797f50d12c3cb6aef991cfd959b06220c4f4b64f508d"),
    "alu32": (4160, "550cd99f32d4402c160fa76a973be8a09c2bc7e9dc12e56c9989d675b66ee33b"),
    "mac2": (4096, "8c6d7c9a6a235ad9a41c563a81f47f917dfab46886de8cca9e6b0146fae28b10"),
}
SUITES = {"base": FROZEN, "extended": EXTENDED}


@dataclass(frozen=True)
class Case:
    name: str
    top: str
    sources: tuple[Path, ...]
    params: dict[str, int]
    inputs: dict[str, int]
    outputs: dict[str, int]

    def args(self, compiler):
        args = [str(compiler), str(self.sources[0])]
        for path in self.sources[1:]:
            args.extend(("--lib", str(path)))
        for key, value in self.params.items():
            args.extend(("-P", f"{key}={value}"))
        return args


def workloads(suite="base"):
    if suite == "extended":
        from ..mac import oracle as mac
        from ..round_robin import oracle as rr
        return [
            Case("pipe", "Pipe", (rig.FIXTURE.with_name("Pipe.xum"), uart.FIFO), {},
                 dict(rst=1, valid_in=1, data_in=8, ready_out=1),
                 dict(ready_in=1, valid_out=1, data_out=8)),
            Case("round_robin", rr.TOP, rr.SOURCES, rr.PARAMS, rr.INPUTS, rr.OUTPUTS),
            Case("alu32", "Alu32", (uart.EXAMPLES / "rv32/Alu32.xum",), {},
                 dict(a=32, b=32, op=4), dict(y=32)),
            Case("mac2", "Mac2", mac.SOURCES, {}, mac.INPUTS, mac.OUTPUTS),
        ]
    if suite != "base":
        raise ValueError(f"unknown suite: {suite}")

    result = [Case(name, c.top, (c.source,), c.params, *measure.interface(c))
              for name, c in zip(("counter", "adder65", "fifo2"), measure.cases(), strict=True)]
    result.append(Case("pair", "Pair", (pair.PAIR, pair.LANE, pair.COUNTER), {"W": 8},
                       dict(rst=1, en_a=1, en_b=1), dict(a=8, b=16)))
    result.append(Case("uart", "UartTx", (uart.TOP, uart.FIFO), {"DIV": 8},
                       dict(rst=1, valid_in=1, data_in=8), dict(ready_in=1, tx=1)))
    sources = (rig.FIXTURE / "Rig.xum", rig.FIXTURE / "lanes/Dual.xum",
               rig.FIXTURE / "lanes/Sender.xum", rig.FIXTURE / "monitor/Monitor.xum",
               *(uart.EXAMPLES / source for source in rig.LIBS.values()))
    result.append(Case("rig", "Rig", sources, {}, dict(rst=1, a=1, b=1, c=1, d=1),
                       dict(ta=1, tb=1, tc=1, td=1, n=16)))
    return result


def vectors(case):
    """Yield (input, before or None, after). Repeated resets have a known before value."""
    if case.name == "pipe":
        from ..project_manifest.fixtures import pipeline
        # Each group drains both queues. Use this edge's ready_out for before,
        # even on a repeated reset. Only the very first before is unknown.
        for i, (pins, after, before) in enumerate(pipeline() * 64):
            yield pins, before if i else None, after
    elif case.name == "round_robin":
        from ..round_robin import oracle
        yield from oracle.vectors()
    elif case.name == "alu32":
        from ..rv32.parts.oracle import alu_vectors
        for pins, result in alu_vectors():
            yield pins, None, result
    elif case.name == "mac2":
        from ..mac.oracle import chain
        yield from chain()
    elif case.name == "uart":
        trace = uart.schedule("burst", 8)
        for pins, (ready0, tx0, ready1, tx1) in zip(trace.inputs, trace.expected, strict=True):
            old = None if ready0 is None else dict(ready_in=ready0, tx=tx0)
            yield pins, old, dict(ready_in=ready1, tx=tx1)
    elif case.name in ("pair", "rig"):
        rows = (list(pair.pair_vectors(8, 1, False)) * 32 if case.name == "pair"
                else rig.stimulus().vectors * 8)
        old = None
        for pins, result, *_ in rows:
            yield pins, old, result
            old = result
    else:
        source, = (c for c in measure.cases() if c.top == case.top)
        inputs, expected = measure.stream(source, 256)
        for line, observation in zip(b"".join(inputs["jsonl"]).splitlines(), expected, strict=True):
            row = json.loads(observation)
            yield json.loads(line)["inputs"], row["before"], row["after"]


def pack(widths, values):
    if widths.keys() != values.keys():
        raise ValueError(f"bad port set: {values}")
    bits = []
    for key, width in widths.items():
        value = values[key]
        if type(value) is not int or not 0 <= value < 1 << width:
            raise ValueError(f"{key} out of range: {value}")
        bits.append(f"{value:0{width}b}")
    return "".join(bits)


def prepare(case, work):
    """Keep expected values away from both command-line simulators."""
    pins, jsonl, checked, rust, rtl = (bytearray() for _ in range(5))
    for i, (inputs, before, after) in enumerate(vectors(case), 1):
        if (before is not None) != ("rst" in case.inputs and i > 1):
            raise ValueError(f"{case.name}: incorrect observation at {i}")
        pins.extend((pack(case.inputs, inputs) + "\n").encode())
        jsonl.extend(measure.encoded(dict(inputs=inputs)))
        row = dict(inputs=inputs, expect=after)
        if before is not None:
            row["before"] = before
        checked.extend(measure.encoded(row))
        rust.extend(measure.encoded(dict(sample=i, before=before, after=after)))
        old = pack(case.outputs, before) if before is not None else "0" * sum(case.outputs.values())
        rtl.extend((old + pack(case.outputs, after) + "\n").encode())
    count = len(jsonl.splitlines())
    if count < 2:
        raise ValueError("empty replay")
    rust.extend(measure.completion("interpreter", count))
    (work / "pins.txt").write_bytes(pins)
    (work / "inputs.jsonl").write_bytes(jsonl)
    (work / "checked.jsonl").write_bytes(checked)
    (work / "case.json").write_text(json.dumps(dict(sources=list(map(str, case.sources)),
                                                   params=case.params)))
    digest = sha256(checked).hexdigest()
    if FROZEN.get(case.name, EXTENDED.get(case.name)) != (count, digest):
        raise ValueError(f"{case.name}: independent stimulus or reference has changed")
    return count, bytes(rust), bytes(rtl), digest
