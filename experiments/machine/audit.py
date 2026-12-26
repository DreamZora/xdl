"""Reconstruct exception boundaries from reported events, independently of pin timing."""
from collections import Counter

from . import bus, csr, firmware


def _check(n, label, actual, expected):
    if actual != expected:
        raise ValueError(f"sample {n} {label}: expected {expected}, got {actual}")


def _state(pins):
    return {name: pins[name] for name in csr.RESET}


def audit(rows, image, base):
    """Verify the reviewed exception list, handler path, status stack and first resume."""
    events = firmware.events(base)
    state = csr.Model()
    regs = [0]*32
    records, handler = [], []
    resume = None
    pc = firmware.BASE
    counts = Counter()
    _check(1, "reset", _state(rows[0][1]), csr.RESET)
    for n, (_, after, pre) in enumerate(rows[1:], 2):
        _check(n, "old CSR", _state(pre), state.regs)
        _check(n, "external stop", pre["fault"], 0)
        word = pre["insn"]
        inputs = csr.IDLE | dict(insn=word, src=regs[word >> 15 & 31], commit=pre["retire"])
        if not (pre["trap"] or pre["retire"]):
            _check(n, "idle", (pre["csr_read"], pre["csr_write"], pre["rd_we"]), (0, 0, 0))
            _check(n, "stable CSR", _state(after), state.regs)
            continue
        if resume is not None:
            _check(n, "first resumed PC", pre["pc"], resume)
            records[-1].update(first_at=n, first="trap" if pre["trap"] else "retire")
            resume = None
        _check(n, "event PC", pre["pc"], pc)
        if pre["trap"]:
            _check(n, "trap retirement", (pre["retire"], pre["rd_we"], pre["next_pc"]), (0, 0, 0))
            if handler or len(records) >= len(events):
                raise ValueError(f"sample {n}: unexpected trap at {pc:#x}")
            fault_pc, cause, value, target = events[len(records)]
            _check(n, "trap PC", pc, fault_pc)
            _check(n, "trap vector", pre["mtvec"], firmware.HANDLER)
            _check(n, "MIE on entry", pre["mstatus"] & 8, 8)
            inputs.update(enter=1, trap_pc=pc, trap_cause=cause, trap_value=value)
            records.append(dict(trap_at=n, pc=pc, cause=cause, mtval=value, resume=target))
            # The fetch error uses ra instead of the ordinary skip-by-four path.
            handler = [firmware.HANDLER + i*4 for i in range(14) if i != 11 or cause == 1]
            pc = firmware.HANDLER
        else:
            counts["commits"] += 1
            dest = word >> 7 & 31
            if handler:
                _check(n, "handler PC", pre["pc"], handler.pop(0))
                if pc == firmware.HANDLER:
                    records[-1]["handler_at"] = n
                if not handler:
                    _check(n, "handler terminator", word, csr.MRET)
            if word == csr.MRET:
                if not records or "return_at" in records[-1] or handler:
                    raise ValueError(f"sample {n}: unexpected MRET")
                resume = records[-1]["resume"]
                _check(n, "MRET target", (pre["mepc"], pre["next_pc"]), (resume, resume))
                _check(n, "MRET status", (pre["mstatus"], after["mstatus"]), (0x1880, 0x1888))
                records[-1]["return_at"] = n
            elif word & 127 == 0x73:
                access = state.outputs(inputs)
                _check(n, "legal CSR", access["legal"], 1)
                _check(n, "old CSR result", (pre["rd_we"], pre["rd"], pre["rd_data"]),
                       (int(bool(dest)), dest, access["old_value"] if dest else 0))
                counts["csr_reads"] += pre["csr_read"]
                counts["csr_writes"] += pre["csr_write"]
            if pre["rd_we"]:
                _check(n, "destination", pre["rd"], dest)
                regs[dest] = pre["rd_data"]
            # The sentinel in s5 detects stale writes to a faulting rd.
            if records:
                _check(n, "fault destination x21", regs[21], 0x35a)
            pc = pre["next_pc"]
        _, _, before = state.step(inputs)
        for key in ("csr_read", "csr_write"):
            _check(n, key, pre[key], before[key])
        _check(n, "updated CSR", _state(after), state.regs)

    if len(records) != len(events) or handler or resume is not None:
        raise ValueError("missing trap, MRET or first instruction after return")
    last = rows[-1][2]
    _check(len(rows), "committed exit", (last["retire"], last["mem_addr"], last["mem_data"],
                                        last["wmask"], last["next_pc"]),
           (1, firmware.EXIT, 1, 15, firmware.STOP))
    return dict(counts, entries=records, exit_at=len(rows),
                bus=bus.audit(rows, image, base, firmware.ram(base)))
