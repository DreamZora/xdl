"""Compare the checked-in vectors with independent Rig and two-queue models."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..hierarchy_probe import rig
from ..stage6a.oracle import vectors_text
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run, write_dut

HERE = Path(__file__).resolve().parent


def pipeline():
    """Two two-entry queues. Inputs match hierarchy_probe/tb.sv."""
    a, b = [], []
    sent = received = stalled = swaps = 0

    def outputs(ready):
        return dict(ready_in=int(len(a) + len(b) < 4 or ready),
                    valid_out=int(bool(b)), data_out=b[0] if b else 0)

    rows = [(dict(rst=1, valid_in=0, data_in=0, ready_out=0), outputs(False), outputs(False))]
    for i in range(1, 101):
        ready = i > 10 and i % 5 != 0
        valid = sent < 32
        pins = dict(rst=0, valid_in=int(valid), data_in=sent, ready_out=int(ready))
        before = outputs(ready)
        if b and ready:
            if b.pop(0) != received:
                raise ValueError("reference delivery out of order")
            received += 1
            swaps += int(valid and before["ready_in"])
        if len(b) < 2 and a:
            b.append(a.pop(0))
        if valid and len(a) < 2:
            a.append(sent)
            sent += 1
        elif valid:
            stalled += 1
        rows.append((pins, outputs(ready), before))
    if (sent, received, stalled, swaps) != (32, 32, 12, 28):
        raise ValueError("unexpected reference handshakes")
    return rows


def pipe_design(top):
    domain = SimpleNamespace(clock="clk", edge="rising", async_sync=False, reset="rst", active_high=True)
    return SimpleNamespace(name=top, latch=None, domains={"default": domain},
                           inputs=dict(clk=1, rst=1, valid_in=1, data_in=8, ready_out=1),
                           outputs=dict(ready_in=1, valid_out=1, data_out=8))


def verify(compiler):
    rows = pipeline()
    for name, vectors in (("rig.jsonl", rig.stimulus().vectors[:96]),
                          ("pipe/backpressure.jsonl", rows)):
        if (HERE / name).read_text() != vectors_text(SimpleNamespace(vectors=vectors)):
            raise ValueError(f"{name}: fixture drift")
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        fifo = run(path, compiler, ROOT / "examples/fifo2/next.xum", "--emit", "v")
        write_dut(path, fifo + "\n" + (ROOT / "experiments/hierarchy_probe/Chain.v").read_text(), "v")
        simulate(path, pipe_design("Chain"), rows, "v")
    print("Rig: 96 reference samples. Chain: 101 samples checked against Verilog.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    verify(cli.parse_args().compiler.resolve())
