"""Audited window.S words, retirement and split-bus schedule, independent of Trial."""

from struct import pack

from ...rv32.contract import BASE, Commit
from ...rv32.core.oracle import Case, phases, request
from ..spec import BUS

WORDS = {
    "bus0": (0x02000093, 0x0A500113, 0x03600193, 0x00208023, 0x00308223,
             0x0040C283, 0x0040C303, 0x0000C383, 0x0000C403, 0x007285B3,
             0x10B02023, 0x10002603, 0x04004683),
    "bus1": (0x04000093, 0x0A500113, 0x03600193, 0x0CD00213, 0x00208023,
             0x00308223, 0x00408423, 0x0040C283, 0x0040C303, 0x0000C383,
             0x0000C403, 0x0080C483, 0x0080C503, 0x007285B3, 0x009585B3,
             0x10B02023, 0x10002603, 0x02004683),
}
RAM = 0x100


def program(key):
    """The last LBU reaches the other configuration's window and must not retire."""
    base, count = BUS[key]
    words = WORDS[key]
    values = [0xA5, 0x36, 0xCD][:count]
    path = [((1, base), None)]
    for i, value in enumerate(values):
        path.append(((2+i, value), None))
    for i, value in enumerate(values):
        path.append((None, ("W", base+4*i, 1, value)))
    for j, i in enumerate([1, 0, 2][:count]):
        for k, value in enumerate((values[i], 0)):
            path.append(((5+2*j+k, value), ("R", base+4*i, 1, value)))
    path.append(((11, 0xDB), None))
    if count == 3:
        path.append(((11, 0x1A8), None))
    total = sum(values)
    path.extend([(None, ("W", RAM, 15, total)), ((12, total), ("R", RAM, 15, total))])
    commits = [Commit(i, BASE+4*i, word, BASE+4*i+4, write, memory)
               for i, (word, (write, memory)) in enumerate(zip(words[:-1], path, strict=True))]
    image = pack(f"<{len(words)}I", *words)
    return Case(key, image, image, commits, fault=5, failed_request=request(64 if key == "bus0" else 32, mask=1))


def schedule(key):
    """Yield (allow, pre-edge, post-edge) including the first synchronous reset."""
    base, count = BUS[key]
    slots = {base+4*i: 0 for i in range(count)}
    ram = 0xDEADBEEF
    response = dict(rsp_valid=0, rsp_error=0, rdata=0)
    stream = iter(phases(program(key)))
    pins = next(stream)

    def observe():
        device = pins["req_valid"] and not pins["fetch"] and pins["addr"] != RAM
        ack = int(device and allow)
        err = int(ack and pins["addr"] not in slots)
        data = slots.get(pins["addr"], 0) if ack and not pins["write_en"] else 0
        ready = ack if device else pins["req_valid"]
        return dict(pins, **response, req_ready=ready, ack=ack, err=err, read_byte=data,
                    irq=int(any(slots.values())), ram=ram)

    allow = 1
    yield allow, None, observe()
    cycle = 1
    while True:
        allow = int(cycle % 5 in (0, 1, 4))
        before = observe()
        if not pins["req_valid"] or before["req_ready"]:
            addr = pins["addr"]
            if pins["fetch"]:
                data = WORDS[key][(addr-BASE)//4]
            elif addr == RAM:
                data = 0 if pins["write_en"] else ram
                if pins["write_en"]:
                    ram = pins["wdata"]
            else:
                data = before["read_byte"]
                if before["ack"] and not before["err"]:
                    slots[addr] = pins["wdata"] if pins["write_en"] else 0
            response = dict(rsp_valid=pins["req_valid"], rsp_error=before["err"], rdata=data)
            pins = next(stream, None)
            if pins is None:
                return
        yield allow, before, observe()
        cycle += 1
