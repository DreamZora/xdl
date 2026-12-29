"""Check actual R8 system rising-edge observations, indexed from zero."""
from ...interrupts.bus import retired_accesses
from ...machine.local import MRET
from ...mcu.audit import _equal
from ...r6c import cpu
from . import (BASE, DATA, DST, ERROR_COUNT, EXIT, FIRST, GPIO, HANDLER, IRQ_COUNT,
               MRET_PC, RESULT, RESULT_PC, SRC, STOP, TX, UART, WATCHDOG, base, image)


def physical_writes(samples, *, reset_edges=()):
    """wr_fire is the grant before RAM reset gating.

    The watchdog is sampled before the rising edge. When a harness also
    asserts external reset, supply affected edges (including release).
    """
    for n, p in enumerate(samples):
        if p["wr_fire"] and not p["wd_reset"] and n not in reset_edges:
            yield n, p


def _writes(samples):
    selected = list(physical_writes(samples))
    first = next((i for i, (_, p) in enumerate(selected) if p["grant_dma"]), 0)
    if first not in (1, 4):
        raise ValueError("expected uncached source word or complete source line")
    expected = []
    for who, address, count in ((0, SRC, first), (1, DST, 64)):
        for i in range(count):
            expected.append((who, address+4*i, FIRST+i*0x01010101, 1 if i == 63 else 15))
    expected.extend([(0, IRQ_COUNT, 1, 15), (0, ERROR_COUNT, 0, 15), (0, EXIT, 1, 15)])
    _equal("RAM writes", len(selected), len(expected))
    for (n, p), want in zip(selected, expected, strict=True):
        actual = tuple(p[k] for k in ("grant_dma", "grant_addr", "wr_data", "wr_strb"))
        _equal(f"sample {n} RAM write", actual, want)
    return first, selected[first-1][0], selected[first][0], selected[first+63][0], selected[-1][0]


def _control(samples, tx_count):
    """The single-slot target accepts AW/W together and responds on the next edge."""
    pending = None
    done = pad = start = ack = 0
    armed = expiry = result = None
    pushes, commands = [], []
    for n, p in enumerate(samples):
        label = f"sample {n}"
        _equal(label + " external state", (p["done"], p["fault"], p["start"], p["ack"],
               p["gpio_oe"], p["gpio_o"], p["wd_reset"], p["cause"]),
               (done, 0, start, ack, pad >> 1, pad & 1, int(n == expiry),
                int(expiry is not None and n >= expiry)))
        start = ack = 0
        write = p["cfg_awvalid"]
        read = p["cfg_arvalid"]
        _equal(label + " paired W", p["cfg_wvalid"], write)
        if write + read + int(bool(pending)) > 1:
            raise ValueError(f"{label}: overlapping MMIO requests")
        _equal(label + " B/R response", (p["cfg_bvalid"], p["cfg_rvalid"]),
               (int(pending == "W"), int(pending == "R")))
        if pending:
            ch = "b" if pending == "W" else "r"
            _equal(label + " MMIO reply", (p[f"cfg_{ch}ready"], p[f"cfg_{ch}resp"]), (1, 0))
            if pending == "R":
                commands.append((n, "R", address, p["cfg_rdata"]))
            pending = None
        if read:
            _equal(label + " AR", (p["cfg_arready"], p["cfg_arprot"]), (1, 0))
            address = p["cfg_araddr"]
            pending = "R"
        addr, word = p["cfg_awaddr"], p["cfg_wdata"]
        _equal(label + " push", p["push"], int(write and addr == UART))
        if write:
            _equal(label + " AW/W", (p["cfg_awready"], p["cfg_awprot"],
                                      p["cfg_wready"], p["cfg_wstrb"]), (1, 0, 1, 15))
            commands.append((n+1, "W", addr, word))
            pending = "W"
            if addr == WATCHDOG and word == 0xa5:
                # 64 decrements, then a registered synchronous reset pulse.
                armed, expiry = n, n+65
            if addr == 0x200c:
                start, ack = int(word == 1), int(word == 2)
            if addr == GPIO:
                pad = word
            if addr == UART:
                _equal(label + " TX payload", p["payload"], word)
                pushes.append(n)
            if addr == RESULT:
                done, result = 1, n
    if pending or armed is None or not done or len(pushes) != tx_count:
        raise ValueError("incomplete peripheral execution")
    return commands, dict(watchdog_arm=armed, watchdog_reset=expiry, push_at=pushes, result_write=result)


def _events(samples, commands, rom):
    state, regs, pc = cpu.RESET.copy(), [0]*32, BASE
    setup, event = [], []
    fresh = True
    retired = used = last = 0
    trap = mret = result = signature = resumed = None
    for n, p in enumerate(samples):
        label = f"sample {n}"
        for k, value in state.items():
            _equal(f"{label} {k}", p[k], value)
        _equal(label + " fault", (p["cpu_fault"], p["error"], p["mip"]), (0, 0, p["irq"] << 11))
        if p["wd_reset"]:
            _equal(label + " watchdog PC", pc, BASE+0x298)
            state, regs, pc, fresh = cpu.RESET.copy(), [0]*32, BASE, True
            continue
        irq = int(fresh and bool(state["mstatus"] & 8) and bool(state["mie"] & p["mip"]))
        _equal(label + " IRQ", (p["trap"], p["interrupt"]), (irq, irq))
        fresh = bool(p["retire"])
        if not (p["retire"] or irq):
            for k in ("rd_we", "wmask", "rmask", "csr_read", "csr_write"):
                _equal(f"{label} idle {k}", p[k], 0)
            continue
        _equal(label + " PC", p["pc"], pc)
        before = tuple(regs)
        transfers = retired_accesses(n, p, rom, regs)
        if irq:
            _equal(label + " IRQ setup", (setup, trap), (cpu.SETUP, None))
            trap, resumed = n, pc
            state.update(mstatus=0x1880, mepc=pc, mcause=0x8000000b, mtval=0)
            pc = HANDLER
            event.append(("IRQ", 2))
            continue
        cpu._commit(label, p, before)
        if result is None:
            retired += 1
        if p["insn"] == MRET:
            _equal(label + " MRET", (pc, p["mip"], p["next_pc"]), (MRET_PC, 0, resumed))
            mret, state["mstatus"] = n, 0x1888
            event.append(("MRET",))
        elif p["csr_read"] or p["csr_write"]:
            cpu._csr(label, state, p, before, setup, event)
        elif len(transfers) == 2:
            op, addr, _, word, _ = transfers[-1]
            if not DATA <= addr < DATA+1024:
                if used == len(commands) or not last < commands[used][0] < n:
                    raise ValueError(f"{label}: no preceding MMIO completion")
                _equal(label + " MMIO", commands[used][1:], (op, addr, word))
                used += 1
            if addr == EXIT:
                signature = n
            if addr == RESULT:
                _equal(label + " result PC", pc, RESULT_PC)
                result = n
            event.append((op, addr, word))
        last, pc = n, p["next_pc"]
    _equal("MMIO count", used, len(commands))
    if None in (trap, mret, signature, result) or pc != STOP:
        raise ValueError("incomplete interrupt, signature or result")
    return event, dict(irq_enter=trap, mret=mret, resumed_pc=resumed, signature_retire=signature,
                       result_retire=result, retired_to_result=retired, mmio=used)


def audit(samples, *, rom=None, tx=TX, report_reads=()):
    """Check both boots, the unchanged DMA program and its reporting suffix."""
    stores, clean, first, finish, signature = _writes(samples)
    commands, timing = _control(samples, len(tx))
    events, retirement = _events(samples, commands, image() if rom is None else rom)
    boot = [("R", WATCHDOG, 0), ("W", WATCHDOG, 0xa5), ("R", WATCHDOG, 1),
            ("W", WATCHDOG, 0), ("W", GPIO, 3), ("R", GPIO, 7), ("W", GPIO, 0),
            ("W", SRC, FIRST), ("R", DST, base.GUARD)]
    _equal("startup", events[:len(boot)], boot)
    stop = events.index(("W", EXIT, 1)) + 1
    program = cpu.workload.check(events[len(boot):stop], "quiet")
    tail = events[stop:]
    for addr, word in report_reads:
        _equal("report read", tail[:1], [("R", addr, word)])
        tail = tail[1:]
    for byte in tx:
        while tail and tail[0] == ("R", UART, 0):
            tail = tail[1:]
        _equal("ready then byte", tail[:2], [("R", UART, 1), ("W", UART, byte)])
        tail = tail[2:]
    _equal("result", tail, [("W", RESULT, 1)])
    start = next(i for i, p in enumerate(samples) if p["start"])
    ack = next(i for i, p in enumerate(samples) if p["ack"])
    if not (timing["watchdog_reset"] < clean < start < first < finish < retirement["irq_enter"]
            < ack < retirement["mret"] < signature < retirement["signature_retire"]
            < timing["push_at"][0] < timing["push_at"][-1] < timing["result_write"]
            < retirement["result_retire"]):
        raise ValueError("invalid reset, DMA, interrupt or report order")
    for n, p in enumerate(samples):
        # SharedRam returns B one edge after the last grant. DMA raises the
        # level after consuming B, and holds it through the acknowledgement.
        _equal(f"sample {n} IRQ level", p["irq"], int(finish+2 <= n <= ack))
        if p["cfg_arvalid"] and p["cfg_araddr"] == 0x200c:
            status = 2 if p["irq"] else int(start < n < finish+2)
            _equal(f"sample {n} status snapshot", samples[n+1]["cfg_rdata"], status)
    return timing | retirement | dict(source_stores=stores, start=start, ack=ack, dma_words=64,
                                     pairs=program["pairs"], guards=program["guards"], tx=tx.hex())


def counterexamples(samples):
    """Flip one observed field at a time without modifying the input trace."""
    summary = audit(samples)
    def first(pin):
        return next(i for i, p in enumerate(samples) if p[pin])

    final = max(i for i, p in physical_writes(samples) if p["grant_dma"])
    failures = {}
    for n, pin in ((summary["watchdog_reset"], "cause"), (first("cfg_awvalid"), "cfg_wstrb"),
                   (first("retire"), "rd_data"), (summary["irq_enter"], "pc"),
                   (summary["mret"], "next_pc"), (final, "wr_strb"),
                   (summary["push_at"][1], "payload"), (summary["result_retire"], "mem_data")):
        altered = samples.copy()
        altered[n] = samples[n] | {pin: samples[n][pin] ^ 1}
        try:
            audit(altered)
        except ValueError as exc:
            failures[pin] = str(exc)
        else:
            raise ValueError(f"missed sample {n} changed {pin}")
    return failures


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path, nargs="+")
    for path in parser.parse_args().samples:
        trace = [json.loads(line) for line in path.read_text().splitlines()]
        print(path, json.dumps(dict(summary=audit(trace), mutations=counterexamples(trace))))
