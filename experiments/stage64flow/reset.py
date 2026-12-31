"""Probe the unsupported unilateral reset after a completely drained link."""
import argparse
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.replay import pack
from ..stage7d.measure import digest
from ..stage8c import bench
from ..stage8c.hardware import FILES
from . import DUT, HERE, SOURCES
from .__main__ import hardware, interpret


def stimulus(count, side):
    """Keep both clocks running. No offer is present during or after the second reset."""
    def slot(offer=0, tx_rst=0, rx_rst=0):
        for level in (0, 1, 0):
            yield dict(tx_clk=level, rx_clk=level, offer=offer, take=1, tx_rst=tx_rst, rx_rst=rx_rst)
    yield from slot(tx_rst=1, rx_rst=1)
    for _ in range(count):
        yield from slot(1)
        for _ in range(9):
            yield from slot()
    yield from slot(tx_rst=int(side != "rx"), rx_rst=int(side != "tx"))
    for _ in range(10):
        yield from slot()


def check(count, side, samples):
    """Detect any delivery with no new acceptance following the drained reset."""
    def bits(sent, received, pending):
        return pack(dict(ready=1, pending=pending, sent=sent, received=received, queued=0),
                    DUT.outputs, True)

    reset = 3 + 30*count + 2  # 1-based second assertion edge
    require(len(samples) == reset + 31, "incomplete reset probe")
    require(samples[reset-2] == bits(count, count, 0), "link must be drained before reset")
    sent = count if side == "rx" else 0
    received = count if side == "tx" else 0
    phantom = side != "both" and count % 2 == 1
    for index, sample in enumerate(samples[reset-1:]):
        # An unpaired odd toggle propagates for two edges and is consumed on the next.
        pending = int(phantom and 6 <= index < 9)
        deliveries = int(phantom and index >= 9)
        require(sample == bits(sent, received+deliveries, pending), f"unexpected result at {reset+index}")
    return dict(events=len(samples), reset=reset, phantom_pending=reset+6 if phantom else None,
                phantom_delivery=reset+9 if phantom else None)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    work = args.out
    work.mkdir(parents=True)
    for source in SOURCES:
        shutil.copyfile(source, work / source.name)
    compiler = args.compiler.resolve(strict=True)
    command = [compiler, "BufferedMeter.xum", "--lib", "EventQueue.xum", "--lib", "Toggle.xum"]
    trials = {}
    for count in (1, 2):
        for side in ("both", "tx", "rx"):
            rows = list(stimulus(count, side))
            vectors = work / f"{side}-{count}.jsonl"
            vectors.write_text("".join(json.dumps(dict(inputs=i)) + "\n" for i in rows))
            observed = interpret(work, command, vectors, len(rows), False)
            trial = check(count, side, observed)
            print(count, side, trial)
            trials[vectors.name] = dict(trial, sha256=digest(vectors))
            bench.prepare(work, DUT, [(row, None) for row in rows])
            for target in FILES:
                hardware(work, command, target, observed)
    report = dict(compiler=digest(compiler), trials=trials,
                  sources={src.name: digest(work / src.name) for src in SOURCES})
    (work / "reset.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if args.compare:
        prior = json.loads((HERE / "reset.json").read_bytes())
        require(dict(prior, compiler=report["compiler"]) == report, "reset behavior changed")


if __name__ == "__main__":
    main()
