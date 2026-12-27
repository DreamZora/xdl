"""Check architectural interrupt boundaries separately from memory and IRQ models."""
import json

from ..axi_lite.live import _finish, replay
from ..machine.local import MRET
from . import bus, firmware, system
from ..rv32.core.live import observe


def boundaries(rows, polling, *, requests=("m0_arvalid", "m0_awvalid", "m0_wvalid")):
    entries, returns, handlers, resumes = [], [], [], []
    commits = 0
    expect_pc = firmware.BASE
    dispatch = None
    inside = False
    for n, (_, after, pre) in enumerate(rows[1:], 2):
        reason = f"sample {n}"
        if pre["trap"] != pre["interrupt"] or (polling and pre["mstatus"] & 8):
            raise ValueError(f"{reason}: unexpected exception or polling enable")
        if pre["interrupt"]:
            if polling or inside or len(entries) >= len(firmware.EVENTS) or n != dispatch:
                raise ValueError(f"{reason}: unexpected interrupt boundary")
            if any(pre[k] for k in ("retire", "rd_we", "csr_read", "csr_write", "wmask", "rmask",
                                    *requests, "psel")):
                raise ValueError(f"{reason}: side effect on interrupt")
            code = firmware.EVENTS[len(entries)][0]
            pending = (0x888, 0x888, 0x888, 0x88, 0x80)[len(entries)]
            if (pre["pc"] != expect_pc or expect_pc != firmware.RESUME or not pre["mstatus"] & 8
                    or pre["mie"] != 0x888 or pre["mip"] != pending):
                raise ValueError(f"{reason}: wrong interrupted PC or eligibility")
            saved = dict(mstatus=0x1880, mepc=expect_pc, mcause=0x80000000 | code,
                         mtvec=firmware.HANDLER, mtval=0)
            for field, value in saved.items():
                if after[field] != value:
                    raise ValueError(f"{reason}: {field} expected {value:#x}, got {after[field]:#x}")
            expect_pc, inside = firmware.HANDLER, True
            entries.append(n)
        elif pre["retire"]:
            commits += 1
            if pre["pc"] != expect_pc:
                raise ValueError(f"{reason}: expected commit PC {expect_pc:#x}")
            expect_pc = pre["next_pc"]
            if pre["pc"] == firmware.HANDLER:
                handlers.append(n)
            if pre["pc"] == firmware.RESUME:
                resumes.append(n)
            if pre["insn"] == MRET:
                if (not inside or pre["mstatus"] != 0x1880 or after["mstatus"] != 0x1888
                        or pre["mepc"] != firmware.RESUME or expect_pc != firmware.RESUME):
                    raise ValueError(f"{reason}: invalid MRET")
                returns.append(n)
                inside = False
            if expect_pc == firmware.RESUME:
                dispatch = n+1
        elif n == dispatch and not polling and len(entries) < len(firmware.EVENTS):
            raise ValueError(f"{reason}: missed immediate interrupt")
    expected = len(firmware.EVENTS)
    if (len(entries) != (0 if polling else expected) or len(returns) != len(entries)
            or len(handlers) != expected or len(resumes) != 1 or inside
            or expect_pc != firmware.STOP or rows[-1][1]["mip"]):
        raise ValueError("incomplete dispatch or resume")
    return dict(commits=commits, entries=entries, returns=returns, handlers=handlers,
                resume=resumes[0], resume_pc=firmware.RESUME)


def audit(rows, image, base, polling):
    return boundaries(rows, polling) | bus.audit(rows, image, base, firmware.ram())


def narrow_claim(image, base):
    """Change LW to LB at byte 1 of the claim word. No read may reach AXI."""
    word = (0x07842303).to_bytes(4, "little")
    if image.count(word) != 1:
        raise ValueError("expected one full-width claim")
    addr = base + 0x79
    pc = firmware.BASE + image.index(word)
    bad = image.replace(word, (0x07940303).to_bytes(4, "little"))
    rows = system.trace(bad, base, stop_on_exception=True)
    _, after, pre = rows[-1]
    if (pre["pc"] != pc or pre["retire"] or not pre["trap"] or pre["interrupt"]
            or after["mcause"] != 5 or after["mtval"] != addr or after["mepc"] != pc
            or after["irq_pending"] != 3 or after["irq_active"]):
        raise ValueError("wrong claim trap or pending state")
    for _, _, pins in rows[1:]:
        if ((pins["m0_arvalid"] and pins["m0_araddr"] >> 2 == addr >> 2)
                or (pins["psel"] and pins["paddr"] >> 2 == addr >> 2)):
            raise ValueError("narrow claim escaped the bridge")
    return rows, dict(pc=pc, mtval=addr, mcause=5, sample=len(rows))


def live(work, command, engine, rows, image, base, polling):
    def exchange(process, active):
        world = system.Environment(image, base)
        actual = []
        locations = {p: "Mcu."+p for p in rows[0][1]}
        for n, (expected, after, pre) in enumerate(rows, 1):
            pins = world.inputs(n)
            if pins != expected:
                raise ValueError(f"sample {n}: live stimulus differs")
            process.stdin.write(json.dumps(dict(inputs=pins)) + "\n")
            process.stdin.flush()
            record = observe(process.stdout.readline(), n, pre if n > 1 else None,
                             after, active, locations)
            actual.append((pins, record["after"], record["before"]))
            world.step(n, record["after"], record["before"])
        _finish(process, active, len(rows))
        if world.memory.ram != firmware.ram() or world.memory.reply:
            raise ValueError("live RAM or final response differs")
        return audit(actual, image, base, polling)

    return replay(work, command, engine, exchange)
