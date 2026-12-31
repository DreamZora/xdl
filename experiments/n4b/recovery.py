"""Warm resets without reloading firmware or RAM, followed by a complete retry."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..mcu.uart import decode
from ..n4a import layout
from ..stage6a.oracle import _check
from ..stage7d.measure import digest
from . import board, control, firmware, generate, system

PROFILE = "irq_retry"
SCAN = control.SIZE//4
RUN = dict(rst=0, inject=1, scan=0, scan_addr=0)
STAGES = ("read", "compute", "write", "response", "finish")


def point(stage, p):
    if stage == "read":
        return p["d_rvalid"] and p["d_rready"]
    if stage == "compute":
        return p["store"]
    if stage == "write":
        return p["grant_dma"] and p["wr_fire"]
    if stage == "response":
        return p["d_bvalid"] and p["d_bready"]
    return p["retire"] and p["wmask"] and p["mem_addr"] == firmware.EXIT


def reference():
    """Choose all cancel edges in the model, before starting the simulator."""
    soc = board.Board(PROFILE)
    def tick(**kwargs):
        pins = RUN | kwargs
        pre = soc.observe(pins)
        soc.advance(pins, pre)
        return pins, soc.observe(pins), pre

    pins, post, _ = tick(rst=1)
    yield pins, post, None
    for stage, count in zip(STAGES, (2, 32, 3, 1, 1), strict=True):
        for _ in range(15000):
            if point(stage, soc.observe(RUN)):
                count -= 1
            yield tick(rst=int(not count and stage != "finish"))
            if not count:
                break
        else:
            raise ValueError(f"{stage}: timeout waiting for cancellation boundary")
        for address in range(SCAN):
            yield tick(rst=1, scan=1, scan_addr=address)


def _store(memory, pre, n):
    at = pre["grant_addr"]-firmware.RAM
    if at % 4 or not 0 <= at <= control.SIZE-4:
        raise ValueError(f"sample {n}: invalid physical address")
    for lane, byte in enumerate(pre["wr_data"].to_bytes(4, "little")):
        if pre["wr_strb"] & (1 << lane):
            memory[at+lane] = byte


def _scan(rows, start, expected, reset):
    rom = firmware.image(PROFILE)
    if len(rows) != SCAN:
        raise ValueError("incomplete recovery scan")
    for i, (pins, post, pre) in enumerate(rows):
        if pins != dict(RUN, rst=1, scan=1, scan_addr=i):
            raise ValueError(f"sample {start+i}: wrong recovery scan index")
        for key, data in (("probe_ram", expected), ("probe_rom", rom)):
            pos = 4*i % len(data)
            want = int.from_bytes(data[pos:pos+4], "little")
            if (pre[key], post[key]) != (want, want):
                raise ValueError(f"sample {start+i}: {key} differs at {pos:#x}")
        for key, value in reset.items():
            if key not in ("probe_ram", "probe_rom") and value != post[key]:
                raise ValueError(f"sample {start+i}: {key} still live after reset")


def audit(rows):
    """Rebuild storage only from physical grants, excluding every reset edge."""
    initial, goal = layout.initial(), layout.expected()
    memory = bytearray(initial)
    reset = rows[0][1]
    if rows[0][0] != dict(RUN, rst=1) or rows[0][2] is not None:
        raise ValueError("missing power-on reset")
    work = firmware.WORK
    saved = initial[work:work+4]
    stages, index = {}, 1
    for stage in STAGES:
        start = index
        writes = reads = stores = interrupts = done = failures = 0
        expected = bytearray(initial if stage != "finish" else goal)
        expected[work:work+4] = saved
        while index < len(rows):
            pins, post, pre = rows[index]
            index += 1
            if pins["rst"]:
                if (stage == "finish" or pins != dict(RUN, rst=1) or not point(stage, pre)
                        or not pre["busy"] or post != reset):
                    raise ValueError(f"sample {index}: wrong {stage} cancellation")
                break
            if pins != RUN:
                raise ValueError(f"sample {index}: unexpected stimulus")
            if pre["wr_fire"]:
                if not pre["grant_dma"] and stage != "finish":
                    expected[work:work+4] = ((int.from_bytes(expected[work:work+4], "little")+1)
                                             & 0xffffffff).to_bytes(4, "little")
                    if pre["grant_addr"] != firmware.RAM+work or pre["wr_strb"] != 15:
                        raise ValueError(f"sample {index}: unexpected CPU write before cancellation")
                _store(memory, pre, index)
                writes += pre["grant_dma"]
            reads += pre["d_rvalid"] & pre["d_rready"]
            stores += pre["store"]
            interrupts += pre["interrupt"]
            done += pre["ack"] & pre["done"]
            failures += pre["ack"] & pre["error"]
            if point("finish", pre):
                if stage != "finish" or pre["pc"] != firmware.FINISH or pre["mem_data"] != 1:
                    raise ValueError(f"sample {index}: unexpected exit")
                break
        else:
            raise ValueError(f"missing {stage} checkpoint")
        want = dict(read=(1, 0, 0), compute=(82, 31, 0), write=(82, 175, 2),
                    response=(82, 175, 4), finish=(246, 525, 442))
        if (reads, stores, writes) != want[stage]:
            raise ValueError(f"sample {index}: wrong {stage} progress")
        if stage == "read" and pre["d_rlast"]:
            raise ValueError(f"sample {index}: expected non-final read response")
        if stage == "response" and pre["d_bresp"] != 2:
            raise ValueError(f"sample {index}: missing error on cancelled B")
        if stage in ("write", "response"):
            expected[0x200:0x200+4*writes] = goal[0x200:0x200+4*writes]
        # A reboot saves and restores the scratch value it finds in RAM.
        saved = bytes(expected[work:work+4])
        if memory != expected:
            first = next(i for i in range(len(memory)) if memory[i] != expected[i])
            raise ValueError(f"sample {index}: unexpected write to {firmware.RAM+first:#x}")
        if (interrupts, failures, done) != ((3, 1, 2) if stage == "finish" else (0, 0, 0)):
            raise ValueError(f"sample {index}: wrong IRQ or completion count")
        _scan(rows[index:index+SCAN], index+1, memory, reset)
        stages[stage] = dict(begin=start+1, edge=index, read_responses=reads, stored=stores,
                             physical_dma_writes=writes, interrupts=interrupts, completed=done,
                             errors=failures, memory_sha256=sha256(memory).hexdigest(),
                             work=int.from_bytes(saved, "little"))
        index += SCAN
    if index != len(rows) or decode(rows) != [49, 50]:
        raise ValueError("unexpected trailing work or serial data")
    return dict(stages=stages, scans=SCAN*len(stages), samples=index, phases=2*index-1)


def run(work, compiler):
    _, _, args = generate.materialize(work, PROFILE)
    binary = digest(compiler)
    rows = list(reference())
    report = audit(rows)
    vectors = work/"recovery.jsonl"
    with vectors.open("w") as stream:
        for pins, post, pre in rows:
            record = dict(inputs=pins, expect=post)
            if pre is not None:
                record["before"] = pre
            stream.write(json.dumps(record, sort_keys=True, separators=(",", ":"))+"\n")
    with (work/"actual").open("w+") as stream:
        cmd = [compiler, *args, "--sim", vectors.name, "--batch-size", "256"]
        result = subprocess.run(cmd, cwd=work, stdout=stream, stderr=subprocess.PIPE,
                                text=True, timeout=120)
        if result.returncode or result.stderr:
            raise ValueError(f"recovery failed: {result.stderr[:500]}")
        stream.seek(0)
        for n, (_, post, pre) in enumerate(rows, 1):
            _check(stream.readline(), dict(sample=n, after=post, before=pre), f"sample {n}")
        _check(stream.readline(), dict(engine="interpreter", checked=n, samples=n, status="ok"), "end")
        if stream.read(1) or digest(compiler) != binary:
            raise ValueError("extra observations or changed compiler")
    return dict(report, vectors_sha256=digest(vectors), compiler_sha256=binary,
                manifest_sha256=digest(work/"project.json"), profile=PROFILE)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=system.DEFAULT)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == compiler:
        cli.error("choose a separate results path")
    with TemporaryDirectory(prefix="xumi-recover-") as tmp:
        report = run(Path(tmp), compiler)
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(text)
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
