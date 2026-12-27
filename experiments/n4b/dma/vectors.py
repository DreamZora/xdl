"""Independent, fixed response schedule and raw memory image. No DUT feedback."""
from ...n4a.engine.model import Engine, FINISH
from ...n4a.layout import STRIDE, expected, initial
from ...r6c import MASTER, STATUS
from ...r6c.bytespec import BASE
from . import DEBUG, INPUTS

QUIET = dict.fromkeys(INPUTS, 0)
IDLE = dict.fromkeys(STATUS | MASTER | {"clear": 1}, 0)
BUSY = dict(IDLE, busy=1)
ERROR = dict(IDLE, error=1, irq=1)
DONE = dict(IDLE, done=1, irq=1)
RAW, FINAL = initial(), expected()
SECOND = BASE + STRIDE


def _read(base, offset, size, number, wait, fail):
    beats = (size+3)//4
    ar = dict(BUSY, arvalid=1, araddr=base+offset, arlen=beats-1, arsize=2, arburst=1)
    for _ in range(wait*(number % 4)):
        yield ar, {}
    yield ar, {"arready": 1}
    for i in range(beats):
        for _ in range(wait*((i+number) % 3)):
            yield dict(BUSY, rready=1), {}
        start = base-BASE+offset+4*i
        peer = dict(rvalid=1, rdata=int.from_bytes(RAW[start:start+4], "little"),
                    rlast=int(i+1 == beats))
        if fail and i == 0:
            peer["rresp"] = 2
        yield dict(BUSY, rready=1), peer


def _write(base, offset, size, number, wait, fail):
    quant = offset >= 0x500
    aw = (0, 20, 0)[number % 3]*wait
    due, step, t = 0, 0, 0
    while t <= aw or step < size:
        pins, peer = BUSY.copy(), {}
        if t <= aw:
            pins.update(awvalid=1, awaddr=base+offset, awlen=(size-1)//4, awsize=2, awburst=1)
            peer["awready"] = int(t == aw)
        count = min(4, size-step)
        if count and t >= due+int(quant)*(count-1):
            index = base-BASE+offset+step
            word = int.from_bytes(FINAL[index:index+count], "little")
            pins.update(wvalid=1, wdata=word, wstrb=(1 << count)-1, wlast=int(step+count == size))
            if t >= due+int(quant)*(count-1)+wait*(number % 3):
                peer["wready"] = 1
                due = t+1
                step += count
        yield pins, peer
        t += 1
    for _ in range(wait*(29 if number == 54 else number % 4)):
        yield dict(BUSY, bready=1), {}
    yield dict(BUSY, bready=1), dict(bvalid=1, bresp=3 if fail else 0)


def _run(base, *, wait=0, read_error=None, write_error=None):
    if base not in (BASE, SECOND):
        return ERROR
    number = 0
    for start, length in ((0x40, 189), (0x100, 135)):
        for j in range(0, length, 16):
            yield from _read(base, start+j, min(16, length-j), number, wait, number == read_error)
            if number == read_error:
                return ERROR
            number += 1
    yield dict(BUSY, clear=1), {}
    for _ in range(FINISH+1):
        yield BUSY, {}
    number = 0
    for start, length in ((0x200, 700), (0x500, 175)):
        for j in range(0, length, 16):
            yield from _write(base, start+j, min(16, length-j), number, wait, number == write_error)
            if number == write_error:
                return ERROR
            number += 1
    return DONE


def _job(base, **options):
    yield IDLE, dict(start=1, base=base)
    status = yield from _run(base, **options)
    yield status, {}
    yield status, dict(start=1, base=SECOND)
    yield status, {}
    yield status, dict(ack=1)


def _plans():
    for addr in (0, BASE-4, BASE+1, BASE+4, SECOND+STRIDE, 0xffffffff):
        yield f"illegal_{addr:x}", addr, {}, None
    yield "read_fault", BASE, dict(read_error=13, wait=1), None
    yield "retry_after_read", BASE, dict(wait=1), None
    yield "write_fault", SECOND, dict(write_error=0), None
    yield "retry_after_write", SECOND, dict(wait=1), None
    yield "cancel_read", BASE, {}, 4
    yield "cancel_compute", BASE, {}, 271
    yield "cancel_write", SECOND, {}, 2269
    yield "final_b_error", BASE, dict(write_error=54), None
    yield "recovery", BASE, {}, None


def suite():
    cycles, starts = [(IDLE, {"rst": 1})], {}
    for name, base, options, cancel in _plans():
        starts[name] = len(cycles)+1
        for i, (pre, pins) in enumerate(_job(base, **options)):
            if i == cancel:
                cycles.append((pre, pins | {"rst": 1}))
                break
            if pre["busy"] and i == 2:
                pins = pins | dict(start=1, base=base ^ STRIDE)
            if pre["busy"] and i == 4:
                pins = pins | dict(ack=1)
            cycles.append((pre, pins))
        else:
            if cancel:
                raise ValueError(f"missed cancellation {name}")
    cycles.append((IDLE, {}))
    engine = Engine()
    scheduled = []
    offset = None
    discard = False
    for pre, stimulus in cycles:
        pins = QUIET | stimulus
        if pre["arvalid"] and pins["arready"]:
            discard = False
            address = pre["araddr"] % STRIDE
            offset = address-0x40+0x100 if address < 0x100 else address+0x100
        read = pre["rready"] and pins["rvalid"]
        if read and pins["rresp"]:
            discard = True
        load = int(read and not discard)
        _, _, old = engine.step(dict(rst=pins["rst"], clear=pre["clear"], load=load,
                                     offset=offset or 0, data_in=pins["rdata"], index=0))
        if load:
            offset += 4
        debug = {k: old[k] if old else 0 for k in DEBUG if k != "clear"}
        scheduled.append((pins, pre | debug))
    return [(pins, post, pre) for (pins, pre), (_, post) in zip(scheduled, scheduled[1:])], starts
