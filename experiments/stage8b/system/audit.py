"""Recover original pins and transaction timing from the *observed* native trace."""
from struct import pack

from ...interrupts import audit as interrupts
from ...mcu import audit, live
from .. import mcu
from . import PROBES, REPLIES, SCAN


def project(rows):
    def bus(signals):
        if signals is None:
            return None
        return {k: v for k, v in signals.items() if k not in PROBES and k not in REPLIES}

    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["scan"] or any(k in pins for k in REPLIES):
            raise ValueError(f"sample {n}: external memory input during execution")
        # Before the first reset the hardware state is intentionally unknown.
        response = after if n == 1 else before
        inputs = {k: v for k, v in pins.items() if k not in SCAN}
        inputs.update({k: response[k] for k in REPLIES})
        yield inputs, bus(after), bus(before)


def check(case, observed):
    ref, meta = case.reference, case.record
    if len(observed) != ref.samples + mcu.SIZE//4:
        raise ValueError("incomplete memory scan")
    rom, ram = bytearray(), bytearray()
    for i, (pins, after, before) in enumerate(observed[ref.samples:]):
        if not (pins["rst"] and pins["scan"] and pins["scan_addr"] == i):
            raise ValueError(f"sample {ref.samples+i+1}: expected reset and scan of word {i}")
        for probe, block in zip(PROBES, (rom, ram), strict=True):
            if after[probe] != before[probe]:
                raise ValueError(f"sample {ref.samples+i+1}: reset modified {probe} word {i}")
            block.extend(pack("<I", after[probe]))
    mcu.replay(ref, rom=rom, final=ram)
    actual = list(project(observed[:ref.samples]))
    events = sorted(mcu._events(actual, ref.resets))
    for got, expected in zip(events, ref.events, strict=True):
        if got != expected:
            raise ValueError(f"expected {expected}, observed {got}")
    if case.stage == "r4c":
        result = live.restart(actual) if case.profile == "reboot" else audit.audit(case.profile, actual)
    else:
        program = ref.rom[:meta["firmware"]["image_bytes"]]
        result = interrupts.audit(actual, program, ref.io_base, case.profile.startswith("poll"))
    if result != meta["observations"]:
        raise ValueError(f"{case.stage}/{case.profile}: archived observations changed")
    return result
