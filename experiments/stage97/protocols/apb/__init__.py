"""Check accepted transfers against R4c's independent register and bus models."""
from itertools import product

from experiments.axi_lite import protocol
from experiments.interconnect.model import DEVICE, MASTER
from experiments.mcu import basic, bridge
from experiments.mcu.generate import APB


def truth(width, completed):
    for sel, enable, write, ready, error in product((0, 1), repeat=5):
        active = int((sel, enable, ready) == (1, 1, 1))
        for data in dict.fromkeys((0, (1 << width) - 1, 1 << (width - 1))):
            pins = dict(psel=sel, penable=enable, pwrite=write, ready_in=ready,
                        fault=error, read_data=data)
            out = dict(pready=ready, pslverr=0, prdata=0, write_fire=0, read_fire=0)
            if active:
                if error:
                    out["pslverr"] = 1
                elif write:
                    out["write_fire"] = 1
                else:
                    out.update(read_fire=1, prdata=data)
            if completed:
                out["completed"] = active
            yield pins, out


def local_request(pins):
    # A waiting target keeps ticking, but the transfer has no effects yet.
    return dict(pins, penable=0) if not pins["ready_in"] else pins


def stalled(cls):
    unit = cls()
    base = dict.fromkeys(cls.INPUTS, 0)
    if "gpio_in" in base:
        base["gpio_in"] = 0xCD987654

    def sample(pins, ready=1):
        pins = dict(base | pins, ready_in=ready)
        _, post, pre = unit.step(local_request(pins))
        return pins, dict(post, pready=ready), dict(pre, pready=ready)

    yield sample(dict(rst=1))
    transfers = iter(cls.exercises())
    for i, (setup, access) in enumerate(zip(transfers, transfers, strict=True)):
        yield sample(setup)
        for _ in range(1 + i % 4):
            yield sample(access, ready=0)
        yield sample(access)
    # Include a rejected transfer under stall even for all-legal GPIO exercises.
    for addr in (0xFFF0, 0):
        setup, access = basic.transfer(addr, 1)
        yield sample(setup)
        yield sample(access, ready=0)
        yield sample(dict(access, rst=int(addr == 0)))
    for pins in basic.transfer(0):
        yield sample(pins)


def stimulus():
    """Exercise simultaneous read/write requests, address skew and B/R backpressure."""
    yield dict(rst=1)
    for addr, word in ((0, 1), (4, 3), (8, 7), (0, 0xDEADBEEF), (0, 0)):
        for n in range(22):
            pins = dict(ready_in=int(n not in (3, 4, 5, 13, 14)),
                        rready=int(n >= 9), bready=int(n >= 17))
            if n == 0:
                pins.update(awvalid=1, awaddr=addr, awprot=5, arvalid=1, araddr=addr, arprot=2)
            if n == 1:
                pins.update(wvalid=1, wdata=word, wstrb=15)
            yield pins
    yield dict(awvalid=1, wvalid=1, wstrb=15, wdata=1)
    yield {}
    yield {}
    yield {}
    yield dict(rst=1)
    yield dict(arvalid=1)
    for _ in range(7):
        yield dict(rready=1, ready_in=1)


def bridge_case(cls):
    link = bridge.Bridge()
    unit = cls()
    inputs = dict(MASTER, rst=1, ready_in=1)
    if cls is basic.Gpio:
        inputs["gpio_in"] = 32
    outputs = DEVICE | APB | cls.OUTPUTS
    rows = []
    for n, event in enumerate(stimulus()):
        pins = dict.fromkeys(inputs, 0) | event
        if cls is basic.Gpio:
            pins["gpio_in"] = 0xDEAD0000 | n

        _, _, old = unit.step(local_request(pins | link.outputs()))
        response = dict(old, pready=pins["ready_in"])
        _, bus_after, bus_before = link.step(pins | response)
        # The target now sees the bridge's next phase and any updated register.
        visible = dict(unit.outputs(local_request(pins | bus_after)), pready=pins["ready_in"])
        rows.append((pins, bus_after | visible, bus_before | response))
    counts = dict(axi=protocol.check(rows), apb=bridge.check_apb(rows))
    if (not all(counts["axi"]["stalls"][ch] for ch in ("b", "r"))
            or not all(counts["apb"][k] for k in ("stalls", "errors", "cancelled"))):
        raise ValueError(counts)
    return inputs, outputs, rows, counts
