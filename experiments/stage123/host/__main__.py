"""Drive generated panel hardware with compiled software accessors, then return read data."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.stage72 import require

HERE = Path(__file__).resolve().parent


def command(*args, data=""):
    return subprocess.run(args, input=data, text=True, stdout=subprocess.PIPE,
                          timeout=30, check=True).stdout


def clients(build):
    for name, driver, dialect in (("c", "gcc", "c11"), ("cxx", "g++", "c++17")):
        command(driver, "-std=" + dialect, "-O2", "-Wall", "-Wextra", "-Werror",
                "-I", build, HERE / "probe.c", "-o", build / name)
    source = shutil.copy(HERE / "probe.rs", build)
    command("rustc", "--edition=2021", "-O", source, "-o", build / "rust")
    return [build / name for name in ("c", "cxx", "rust")]


def observe(program, snapshots=()):
    payload = "".join(" ".join(map(str, words)) + "\n" for words in snapshots)
    return [list(map(int, line.split())) for line in command(program, data=payload).splitlines()]


def software(program, gain_offset, mask):
    constants, reads, gain, pending = observe(program)
    offsets = [gain_offset, 4, 8, 12]
    masks = [mask, 0xff, 0xfff, 0xff]
    require(constants == [*offsets, *masks, 0x123, 0, 0], (program, constants))
    tags = [0xffffff00 | (4 * i) for i in range(5)]
    require(reads == [tags[o // 4] & m for o, m in zip(offsets, masks)], (program, reads))
    # Derive real byte offsets from the words touched, not from exported constants.
    addresses = [r & 0xff for r in reads]
    writes = []
    for before, after in ((tags, gain), (gain, pending)):
        changed = [(4 * i, new) for i, (old, new) in enumerate(zip(before, after, strict=True))
                   if old != new]
        require(len(changed) == 1, (program, changed))
        writes.extend(changed)
    require(writes == [(gain_offset, 0xffffe7a5 & mask), (8, 0xc33)], (program, writes))
    return addresses, writes


def access(addr=0, data=None, **extra):
    pins = dict(rst=0, req=1, wr=int(data is not None), addr=addr,
                wdata=data or 0, wstrb=0 if data is None else 15,
                ready=1, hw_version=0x91, set_pending=0, set_errors=0)
    return {"inputs": pins | extra}


def run_panel(compiler, build, rows):
    out = command(compiler, build / "panel.xum", "--sim", "-",
                  data="".join(json.dumps(row) + "\n" for row in rows))
    frames = list(map(json.loads, out.splitlines()))
    summary = frames.pop()
    require(summary["status"] == "ok" and summary["samples"] == len(frames) == len(rows), summary)
    return frames


def round_trip(compiler, build, program, gain_offset, mask):
    addresses, writes = software(program, gain_offset, mask)
    reads = [access(addr) for addr in addresses]
    frames = run_panel(compiler, build, [
        access(rst=1, req=0), access(req=0, set_pending=0xd5b, set_errors=0x56), *reads,
        *(access(addr, data, set_pending=3 if addr == 8 else 0) for addr, data in writes),
        *reads,
    ])
    for n, frame in enumerate(frames[2:], 3):
        require(frame["before"]["ack"] and not frame["before"]["err"], (program, n, frame))

    # The first sample sees pending events before the read-clear edge. The
    # second sees the W1C result with the simultaneous hardware set winning.
    expected = [[0x123, 0x91, 0xd5b, 0x56],
                [0xffffe7a5 & mask, 0x91, (0xd5b & ~0xc33) | 3, 0]]
    snapshots = []
    for first, want in zip((2, 8), expected):
        words = [0] * 5
        frame_set = frames[first:first + 4]
        values = [frame["before"]["rdata"] for frame in frame_set]
        require(values == want and frame_set[-1]["after"]["q_errors"] == 0,
                (program, first, values))
        for addr, value in zip(addresses, values):
            words[addr // 4] = value
        snapshots.append(words)
    readbacks = observe(program, snapshots)[4:]
    require(readbacks == expected, (program, snapshots))
    return dict(read_addresses=addresses, writes=writes, readbacks=readbacks)


def check(compiler, work):
    source = (HERE.parent / "panel.toml").read_text()
    moved = source.replace("offset = 0x00", "offset = 0x10").replace("width = 12", "width = 9", 1)
    records = {}
    for revision, desc, offset, mask in (("original", source, 0, 0xfff), ("moved", moved, 16, 0x1ff)):
        spec = work / (revision + ".toml")
        spec.write_text(desc)
        build = work / revision
        command(sys.executable, "-m", "xumi_tools.regmap", spec, "--out", build)
        for program in clients(build):
            result = round_trip(compiler, build, program, offset, mask)
            if revision in records:
                require(result == records[revision], (revision, program))
            records[revision] = result
            if revision == "moved":
                _, prior = software(work / "original" / program.name, 0, 0xfff)
                _, bad = run_panel(compiler, build, [access(rst=1, req=0), access(*prior[0])])
                require(bad["before"]["ack"] == bad["before"]["err"] == 1
                        and bad["after"]["q_gain"] == 0x123, (program, bad))
                records["stale_gain"] = dict(addr=prior[0][0], err=bad["before"]["err"],
                                             unchanged=bad["after"]["q_gain"])
    return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(check(args.compiler.resolve(strict=True), Path(tmp)), indent=2))
