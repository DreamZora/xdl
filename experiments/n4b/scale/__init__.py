"""Replicate the N4b system with independently scheduled instruction acceptance."""
from functools import cache
from hashlib import sha256
import json

from .. import board, firmware, generate
from ...mcu import replay
from ...stage8b.system import IMAGES

TOP = "Fabric"
BANK = 16
CLOCK = "timing for Fabric { clock clk = 10ns }\n"
PARK = 1 << 62
FLAGS = ("retire", "start", "done", "error", "c_req", "d_req", "grant", "grant_dma",
         "wr_fire", "rd_fire", "store", "tx", "grant_last", "d_rvalid", "d_wvalid")
SIZES = (2, 15, 16, 153, 154, 1536, 1537)


def layout(n):
    if not 2 <= n < 2048:
        raise ValueError("origin plus system index must fit 11 bits")
    return [min(n-i, BANK) for i in range(0, n, BANK)]


def scheduled():
    source = generate.top_source()
    wires = {line.split()[1]: line.split(" = ")[1] for line in source.splitlines()
             if line.strip().startswith("drive ")}
    logic = f"""        let commit_exit = cpu.retire & (cpu.wmask == 15) & (cpu.mem_addr == {firmware.EXIT})
                        & (cpu.mem_data == 1) & (cpu.pc == {firmware.FINISH})
"""
    fields = ["bridge.arvalid & bus_arready", *(wires[k] for k in FLAGS), "shared.wr_strb",
              "slice(shared.grant_addr, 11, 2)", "shared.wr_fire ? shared.wr_data : shared.rd_data"]
    packet = fields[-1]
    for signal in reversed(fields[:-1]):
        packet = f"cat({signal}, {packet})"
    # scan takes precedence over the parked packet on the first reset edge.
    patches = {
        "in clk: clock,": "in clk: clock, in slot: uint[11], out tap: uint[63],",
        "        let rom_read": """        reg age: uint[11] = 0
        reg exited: bit = 0
        let released = age == slot
        let rom_read""",
        "rom_read ? boot.arready": "rom_read ? boot.arready & released",
        "arvalid = bridge.arvalid & rom_read,": "arvalid = bridge.arvalid & rom_read & released,",
        "        next saved_cfg": logic+f"""        let packet = {packet}
        next age = released ? age : age +% 1
        next exited = exited | commit_exit
        next saved_cfg""",
        "        drive retire =": f"""        drive tap = scan ? cat(slice(packet, 30, 0) & 0, shared.probe)
                  : exited ? {PARK} : cat(exited, packet)
        drive retire =""",
    }
    for old, new in patches.items():
        if source.count(old) != 1:
            raise ValueError(f"N4b source drift at {old}")
        source = source.replace(old, new)
    return source


def group(name, widths, *, swap=False, broken=False):
    leaf = name != TOP
    ports = ["in clk: clock", "in rst: bit", "in origin: uint[11]", "in scan: bit",
             "in scan_addr: uint[10]", *(f"out y{i}: uint[63]" for i in range(sum(widths)))]
    lines = [f"module {name}(", "    "+",\n    ".join(ports), ") {", "    sync rising(clk) reset high(rst) {"]
    offset, drives = 0, []
    for i, width in enumerate(widths):
        child = generate.TOP if leaf else f"Bank{width}"
        extra = "inject = 0, slot" if leaf else "origin"
        start = f"origin +% {offset}" if offset else "origin"
        lines.append(f"        inst p{i} = {child}(clk = clk, rst = rst, scan = scan,"
                     f" scan_addr = scan_addr, {extra} = {start})")
        for j in range(width):
            suffix = "tap" if leaf else f"y{j}"
            target = offset+j
            if swap and target < 2:
                target = 1-target
            driver = "bad" if broken and target == 0 else f"p{i}.{suffix}"
            drives.append(f"        drive y{target} = {driver}")
        offset += width
    return "\n".join([*lines, *drives, "    }", "}", ""])


def project(work, n, *, archived=False):
    _, graph, _ = generate.materialize(work, "poll")
    suffix = ".xdl" if archived else ".xum"
    # The single-board generator materializes the frozen N4b source inventory.
    if not archived:
        for source in work.glob("*.xdl"):
            source.rename(source.with_suffix(suffix))
    (work/(generate.TOP+suffix)).write_text(scheduled())
    groups = layout(n)
    for width in sorted(set(groups)):
        (work/f"Bank{width}{suffix}").write_text(group(f"Bank{width}", [1]*width))
    (work/(TOP+suffix)).write_text(group(TOP, groups))
    (work/("clock"+suffix+"t")).write_text(CLOCK)
    # The base manifest refers to the unmodified single-system top.
    (work/"project.json").unlink()
    cmd = replay.command(work, TOP, suffix=suffix)
    for key, path in IMAGES.items():
        cmd.extend(["--image", key+"="+path])
    return graph, cmd


def pack(view):
    value = view["m0_arvalid"] & view["m0_arready"]
    for field in FLAGS:
        value = value*2 + view[field]
    value = value*16 + view["wr_strb"]
    value = value*1024 + (view["grant_addr"]//4 % 1024)
    return (value << 32) | view["wr_data" if view["wr_fire"] else "mem_rd_data"]


@cache
def single():
    execution, final = [], []
    for pins, post, pre in board.trace("poll"):
        if pins["scan"]:
            final.append(post["probe_ram"])
        else:
            execution.append(pack(post))
            if pre and pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
                if pre["pc"] != firmware.FINISH or pre["mem_data"] != 1:
                    raise ValueError("reference did not retire the exit store")
                execution[-1] = PARK
    if len(final) != 1024 or execution[-1] != PARK:
        raise ValueError("incomplete reference")
    return execution, final


def vectors(n, limit=None, origin=1):
    if origin < 1 or origin+n > 2048:
        raise ValueError("invalid system slots")
    execution, final = single()
    duration = len(execution)+origin+n-2
    previous = None
    for t in range(min(limit, duration) if limit else duration):
        pins = dict(rst=int(t == 0), origin=origin, scan=0, scan_addr=0)
        post = {f"y{i}": execution[min(max(t-i-origin+1, 0), len(execution)-1)] for i in range(n)}
        row = dict(inputs=pins, expect=post)
        if previous is not None:
            row["before"] = previous
        yield row
        previous = post
    if limit:
        return
    for i, word in enumerate(final):
        pins = dict(rst=1, origin=origin, scan=1, scan_addr=i)
        post = dict.fromkeys(previous, word)
        yield dict(inputs=pins, before=post, expect=post)


def stimulus(work, n, limit=None, origin=1):
    fingerprint = sha256()
    with (work/"vectors.jsonl").open("wb") as f:
        for i, row in enumerate(vectors(n, limit, origin), 1):
            data = (json.dumps(row, separators=(",", ":"))+"\n").encode()
            fingerprint.update(data)
            f.write(data)
    return dict(samples=i, sha256=fingerprint.hexdigest())
