"""Offline software oracle. No SoC generation, cache, AXI or UART implementation."""
from struct import pack_into, unpack_from

from ...interrupts.local import INPUTS
from ...machine.local import MRET
from ...mcu.audit import _equal
from ...r6b.model import Core
from . import (BASE, DATA, DST, EXIT, FINISH, FIRST, GPIO, HANDLER, LENGTH, MRET_PC,
               RESULT, RESULT_PC, SRC, TX, UART, WATCHDOG, data, expected, image)


def execute(rom=None, *, fault="", blocked=2):
    """Run both boots on the existing split-port CPU model with one-cycle replies."""
    if fault not in ("", "gpio", "copy", "tail", "guard", "irq"):
        raise ValueError("unknown firmware test fault")
    rom = image() if rom is None else rom
    cpu, ram = Core(), bytearray(data())
    cause = deadline = completion = status = gpio = 0
    polls = 0
    reply = None
    tx, commands, starts = [], [], []
    interrupts, returns, signatures, reads = [], [], [], []
    result = 0
    first_pc = True
    for n in range(1, 10000):
        reset = n == 1 or n == deadline
        if reset:
            if n == deadline:
                cause = 1
                _equal("before watchdog reset", (commands, ram), ([("R", WATCHDOG, 0),
                       ("W", WATCHDOG, 0xa5)], data()))
            starts.append(n)
            first_pc = True
            reply = None
        if n == completion:
            status = 4 if fault == "irq" else 2
            ram[DST-DATA:DST-DATA+LENGTH] = ram[SRC-DATA:SRC-DATA+LENGTH]
            where = {"copy": DST-DATA+8, "tail": DST-DATA+255, "guard": 0x300}
            if fault in where:
                ram[where[fault]] ^= 1
        pins = dict.fromkeys(INPUTS, 0) | dict(
            rst=int(reset), req_ready=int(reply is None), meip=int(status >= 2),
            rsp_valid=int(reply is not None), rdata=reply or 0)
        _, post, pre = cpu.step(pins)
        reply = None
        if reset:
            continue
        if pre["trap"]:
            _equal("external interrupt", (pre["interrupt"], post["mepc"], post["mcause"]),
                   (1, pre["pc"], 0x8000000b))
            interrupts.append(pre["pc"])
        if pre["retire"]:
            if first_pc:
                _equal("reset vector", pre["pc"], BASE)
                first_pc = False
            if pre["pc"] == HANDLER:
                _equal("handler entry", len(interrupts), 1)
            if pre["insn"] == MRET:
                _equal("MRET", (pre["pc"], pre["next_pc"], post["mstatus"]),
                       (MRET_PC, interrupts[-1], 0x1888))
                returns.append(pre["next_pc"])
            if pre["mem_addr"] == EXIT and pre["wmask"]:
                _equal("signature PC", pre["pc"], FINISH)
                signatures.append(pre["mem_data"])
            if pre["pc"] == RESULT_PC:
                _equal("result store", (pre["mem_addr"], pre["wmask"], pre["mem_data"]),
                       (RESULT, 15, result))
                break
        if not pre["req_valid"]:
            continue
        addr, value = pre["addr"], pre["wdata"]
        if addr % 4 or pre["strb"] != 15:
            raise ValueError(f"invalid word access at {addr:#x}")
        if pre["fetch"]:
            if not BASE <= addr <= BASE+len(rom)-4:
                raise ValueError("fetch outside ROM")
            reply = unpack_from("<I", rom, addr-BASE)[0]
        elif DATA <= addr < DATA+len(ram):
            if pre["write_en"]:
                pack_into("<I", ram, addr-DATA, value)
                reply = 0
            else:
                reads.append(addr)
                reply = unpack_from("<I", ram, addr-DATA)[0]
        elif not pre["write_en"]:
            if addr == UART:
                polls += 1
                reply = int(polls > blocked)
            elif addr == GPIO:
                reply = gpio | (0 if fault == "gpio" else 4)
            elif addr == WATCHDOG:
                reply = cause
            elif addr == 0x200c:
                reply = status
            else:
                raise ValueError(f"unknown device read {addr:#x}")
            commands.append(("R", addr, reply))
        else:
            commands.append(("W", addr, value))
            reply = 0
            if addr == WATCHDOG:
                deadline = n+64 if value == 0xa5 else 0
            elif addr == GPIO:
                gpio = value
            elif addr == UART:
                _equal("polls before TX", polls, blocked+1)
                polls = 0
                tx.append(value)
            elif addr == RESULT:
                result = value
            elif addr == 0x200c and value == 1:
                _equal("source before DMA", unpack_from("<I", ram, SRC-DATA)[0], FIRST)
                completion, status = n+48, 1
            elif addr == 0x200c and value == 2:
                _equal("ack after completion", status, 2)
                status = 0
            elif addr not in (0x2000, 0x2004, 0x2008):
                raise ValueError(f"unknown device write {addr:#x}")
    else:
        raise ValueError("firmware timeout")
    _equal("boots", len(starts), 2)
    _equal("GPIO release", gpio, 0)
    _equal("frame", bytes(tx), b"" if fault else TX)
    signature = {"gpio": 8, "copy": 4, "tail": 5, "guard": 6, "irq": 7}.get(fault, 1)
    _equal("signature", signatures, [signature])
    _equal("result", result, 2 if fault else 1)
    if not fault:
        _equal("MRET count", (len(interrupts), returns), (1, interrupts))
        _equal("RAM", ram, expected())
        _equal("readback", reads, [DST] + [a+i for i in range(0, 256, 4) for a in (SRC, DST)]
               + [DATA+i for i in (0x3c, 0x140, 0x1fc, 0x300)])
        io = [t for t in commands if not (t[0] == "R" and t[1] in (UART, 0x200c))]
        _equal("ordered device operations", io, [
            ("R", WATCHDOG, 0), ("W", WATCHDOG, 0xa5), ("R", WATCHDOG, 1), ("W", WATCHDOG, 0),
            ("W", GPIO, 3), ("R", GPIO, 7), ("W", GPIO, 0), ("W", 0x2000, SRC),
            ("W", 0x2004, DST), ("W", 0x2008, 253), ("W", 0x200c, 1), ("W", 0x200c, 2),
            *(("W", UART, byte) for byte in TX), ("W", RESULT, 1)])
    return dict(samples=n, boots=starts, interrupts=interrupts, returns=returns,
                signature=signature, tx=bytes(tx).hex(), result=result)


def audit(samples):
    """Audit actual SoC events independently of the standalone software fixture."""
    from .audit import audit as inspect
    return inspect(samples)
