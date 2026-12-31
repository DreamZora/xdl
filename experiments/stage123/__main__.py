"""Replay a sparse recorder map against a byte-array and sticky-event model."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys

from experiments.stage78lang.replay import call, require
from experiments.stage97.protocols.apb.__main__ import hardware, replay

HERE = Path(__file__).resolve().parent
INPUTS = dict(rst=1, req=1, wr=1, addr=32, wdata=32, wstrb=4, ready=1,
              set_overflow=1, set_triggers=17, hw_position=32)
OUTPUTS = dict(ack=1, err=1, rdata=32, q_start_addr=32, q_overflow=1, q_triggers=17)


def capture():
    pointer = bytearray.fromhex("5a5aa5a5")
    overflow = 0
    fired = {0, 16}
    rows = []

    def cycle(addr, *, rst=0, req=1, wr=0, ready=1, wdata=0, lanes=0, over=0, pulse=0):
        nonlocal overflow
        position = 0xffffffff - len(rows)
        pins = dict(rst=rst, req=req, wr=wr, addr=addr, wdata=wdata, wstrb=lanes, ready=ready,
                    set_overflow=over, set_triggers=pulse, hw_position=position)
        done = bool(req and ready)
        legal = addr in ([0x40, 0x44] if wr else [0x40, 0x44, 0x50, 0xfffffffc])

        def sample():
            word = int.from_bytes(pointer, "little")
            events = sum(1 << n for n in fired)
            values = {0x40: word, 0x44: overflow, 0x50: events, 0xfffffffc: position}
            return dict(ack=int(done), err=int(done and not legal),
                        rdata=values.get(addr, 0) if done and not wr else 0,
                        q_start_addr=word, q_overflow=overflow, q_triggers=events)

        old = sample()
        if rst:
            pointer[:] = bytes.fromhex("5a5aa5a5")
            overflow = 0
            fired.clear()
            fired.update((0, 16))
        else:
            if done and legal:
                if wr and addr == 0x40:
                    for lane, octet in enumerate(wdata.to_bytes(4, "little")):
                        if lanes & (1 << lane):
                            pointer[lane] = octet
                if wr and addr == 0x44 and lanes & wdata & 1:
                    overflow = 0
                if not wr and addr == 0x50:
                    fired.clear()
            overflow |= over
            fired.update(n for n in range(17) if pulse & (1 << n))
        rows.append((pins, sample(), old if rows else None))

    cycle(0x40, rst=1, req=0)
    for lanes in range(16):
        value = (0x11223344 * (lanes + 1)) & 0xffffffff
        cycle(0x40, wr=1, wdata=value, lanes=lanes, ready=0, over=1)
        cycle(0x40, wr=1, wdata=value, lanes=lanes)
        cycle(0x40)
        cycle(0x44, wr=1, wdata=1, lanes=lanes, over=lanes >> 3)
        cycle(0x44)
        cycle(0x50, ready=0, pulse=1 << lanes)
        cycle(0x50, pulse=1 << 16)
        cycle(0x50)
        cycle(0x50)
        cycle(0xfffffffc)
    for addr in (0, 0x41, 0x48, 0x4c, 0x50, 0xfffffffc, 0xffffffff):
        cycle(addr, wr=1, wdata=0xffffffff, lanes=15)
        cycle(addr)
    cycle(0x40, wr=1, wdata=0, lanes=15, ready=0)
    cycle(0x40, rst=1, over=1, pulse=2, wr=1, wdata=0, lanes=15)
    cycle(0x40)
    cycle(0x50)
    return rows


def run(directory, compiler):
    smoke = {}
    for name in ("panel", "capture"):
        subprocess.run([sys.executable, "-m", "xumi_tools", "regmap",
                        HERE / f"{name}.toml", "--out", directory / name], check=True)
        work = directory / name
        cmd = [compiler, f"{name}.xum"]
        trace = call(work, *cmd, "--sim", f"{name}.jsonl")
        summary = json.loads(trace.splitlines()[-1])
        require(summary["status"] == "ok" and summary["checked"] == summary["samples"], name)
        smoke[name] = summary["checked"]
    work = directory / "capture"
    cmd = [compiler, "capture.xum"]
    rows = capture()
    samples = replay(work, cmd, rows)
    mapped = hardware(work, cmd, "capture", INPUTS, OUTPUTS, rows)
    return dict(smoke=smoke, samples=samples, hardware=mapped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), args.compiler.resolve(strict=True)), indent=2))
