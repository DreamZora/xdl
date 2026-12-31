"""Exhaust the small bank splits, then check release against an edge count."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import invoke, success

from .ram import LIB


def decode(work, compiler, engine):
    checked = 0
    for low in range(1, 9):
        for high in range(1, 9):
            text = []
            inputs = []
            for addr in range(1 << (low + high - 1).bit_length()):
                for enable in (0, 1):
                    inputs.append((addr, enable))
                    text.append(json.dumps(dict(inputs=dict(addr=addr, enable=enable))))
            (work / "pins.jsonl").write_text("\n".join(text) + "\n")
            cmd = [compiler, LIB / "trial/bank_split.xum", "-P", f"L={low}", "-P", f"H={high}"]
            result = invoke(work, cmd, "--engine", engine, "--sim", "pins.jsonl")
            replies = [json.loads(line) for line in success(result).splitlines()]
            require(replies.pop() == dict(samples=len(inputs), checked=0, status="ok", engine=engine),
                    "wrong number of inputs or selected engine")
            for (addr, enable), reply in zip(inputs, replies, strict=True):
                pins = reply["after"]
                want_low = enable and addr < low
                want_high = enable and low <= addr < low + high
                require(pins["lo"] == want_low and pins["hi"] == want_high
                        and (not want_low or pins["lo_row"] == addr)
                        and (not want_high or pins["hi_row"] == addr - low)
                        and (low > 1 or pins["lo_row"] == 0) and (high > 1 or pins["hi_row"] == 0),
                        f"{engine}: bank selection mismatch at L={low}, H={high}, addr={addr}")
                checked += 1
    return checked


def release(work, compiler, n):
    def levels():
        yield 0, 1, None
        # Interrupt a release, stop one edge short, then hold past saturation.
        for duration in (1, 1 + n, 4 + 2 * n):
            yield 0, 0, 0
            yield 0, 1, 0
            for edge in range(1, duration + 1):
                ready = int(edge >= n + 2)
                yield 1, 1, ready
                yield 0, 1, ready
        yield 0, 0, 0

    payload = [dict(inputs=dict(clk=clock, rst_n=rst), expect=dict(ready=ready))
               for clock, rst, ready in levels()]
    (work / "steps.jsonl").write_text("".join(json.dumps(p) + "\n" for p in payload))
    cmd = [compiler, LIB / "trial/reset_ready.xum", "-P", f"N={n}"]
    result = invoke(work, cmd, "--events", "steps.jsonl")
    lines = success(result).splitlines()
    require(json.loads(lines.pop()) == dict(engine="interpreter", status="ok", checked=len(payload),
                                           events=len(payload)), "incomplete startup")
    require([json.loads(line)["after"] for line in lines] == [p["expect"] for p in payload],
            f"N={n} release trace differs")
    return len(payload)


def units(compiler, orc):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        decoders = {engine: decode(work, binary, engine)
                    for engine, binary in (("interpreter", compiler), ("orc", orc))}
        release_events = {str(n): release(work, compiler, n) for n in (1, 2, 3, 7, 16)}
        return dict(decoders=decoders, release_events=release_events)
