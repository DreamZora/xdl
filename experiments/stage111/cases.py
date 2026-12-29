"""Independent vectors, complete V1 replies and mismatch probes."""
from collections import deque
from pathlib import Path
from random import Random

from ..stage7d.engine_errors import lines, observations
from ..stage72 import require
from ..stage74 import encoded
from ..stage100 import orc

HERE = Path(__file__).parent / "design"
CASES = ("mac1", "fifo2", "ram", "cdc", "history")
LENGTHS = {"reuse": 2, "block": 256, "medium": 8192, "long": 16384}


def history():
    # A lane stores accepted data, not the last 32 wall-clock cycles.
    rng = Random(111)
    lanes = [deque([0] * 32, maxlen=32) for _ in range(32)]
    visible = 0
    for i in range(LENGTHS["long"]):
        rst = int(i % 4096 == 0)
        advance = 0xffffffff if i < 65 else rng.getrandbits(32)
        data = 1 << (i - 1) if 1 <= i <= 32 else rng.getrandbits(32)
        row = dict(inputs=dict(rst=rst, advance=advance, data=data))
        if i:
            row["before"] = dict(delayed=visible)
        if rst:
            for q in lanes:
                q.extend([0] * 32)
        else:
            for j, q in enumerate(lanes):
                if (advance >> j) & 1:
                    q.append(data >> j & 1)
        visible = sum(q[0] << j for j, q in enumerate(lanes))
        yield row | dict(expect=dict(delayed=visible))


def vectors(name):
    if name == "history":
        files = {f: (HERE / f).read_text() for f in ("history.xdl", "hold_bit.xdl")}
        return files, {}, list(history()), ["hold_bit", "history"]
    if name in orc.CASES:
        stem, params = orc.design(name)
        src = orc.HERE / f"{stem}.xdl"
        return {src.name: src.read_text()}, params, [r for r, _ in orc.stream(name)], ["Trial"]
    _, files, block, *_, top, params, _ = orc.memory() if name == "ram" else orc.cdc()
    rows = []
    for i in range(LENGTHS["long"]):
        row = block[i % len(block)]
        if name == "ram" and i and not i % len(block):
            # Each segment ends empty and idle, with the same ready value.
            row = row | dict(before=block[-1]["expect"])
        rows.append(row)
    return files, params, rows, [top]


class Workload:
    def __init__(self, path, name):
        self.path = path
        path.mkdir()
        self.name = name
        files, params, rows, modules = vectors(name)
        events = name == "cdc"
        for file, text in files.items():
            (path / file).write_text(text)
        require(len(rows) == LENGTHS["long"], name)
        (path / "case.json").write_bytes(encoded(dict(sources=list(files), params=params, events=events)))
        top, *libs = files
        request = dict(version=1, top=top, libs=libs, params=params)
        mode = "events" if events else "sim"
        header = dict(version=1, top=modules[-1], ok=True, artifacts={}, plan_reused=False,
                      timing_rebound=True, rebuilt=modules, reused=[])
        source = (encoded(request), encoded(header))
        header.update(timing_rebound=False, rebuilt=[], reused=modules)
        self.engines = ["interpreter"] if name in ("ram", "cdc") else ["interpreter", "orc"]
        self.calls = {e: {"source": source} for e in self.engines}
        trace = observations(rows, mode)
        for step, n in LENGTHS.items():
            (path / step).write_bytes(lines(rows[:n]))
            body = lines(trace[:n]).replace(b"\n", b",")
            for engine, calls in self.calls.items():
                req = encoded(request | {mode: step, "engine": engine})
                counts = {"events" if events else "samples": n}
                end = encoded(dict(checked=n, engine=engine, status="ok", **counts)).rstrip()
                for key in (("first", "reuse") if step == "reuse" else (step,)):
                    head = encoded(header | dict(plan_reused=key != "first"))[:-2]
                    calls[key] = (req, head + b',"trace":[' + body + end + b"]}\n")
        self.prefix = trace[:1024]
        pin = {"mac1": "dout", "fifo2": "dout", "ram": "used",
               "cdc": "vo", "history": "delayed"}[name]
        phase = "expect" if events else "before"
        row = rows[1024]
        value = row[phase][pin]
        bad = row | {phase: row[phase] | {pin: value ^ 1}}
        (path / "fault").write_bytes(lines(rows[:1024]) + encoded(bad) + b"{broken\n")
        self.bad = request | {mode: "fault"}
        self.event = dict(kind="event" if events else "sample", inputs=row["inputs"], index=1025,
                          signal=pin, phase="after" if events else "before", expected=value ^ 1, actual=value)
        self.origin = {
            "mac1": ("mac.xdl", 22, 22), "fifo2": ("fifo.xdl", 31, 28),
            "ram": ("fifo.xdl", 26, 22), "cdc": ("cdc.xdl", 14, 25),
            "history": ("history.xdl", 17, 25),
        }[name]

    def verify_fault(self, response):
        diag = response["diagnostic"]
        pos = diag["primary"]
        require(response["ok"] is False and response["trace"] == self.prefix
                and diag["code"] == "E_MISMATCH" and diag["event"] == self.event
                and (pos["file"], pos["line"], pos["column"]) == self.origin
                and diag["secondary"]["file"] == "fault" and diag["secondary"]["line"] == 1025,
                f"{self.name}: wrong mismatch or prefix: {diag}")
