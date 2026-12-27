"""Independent two-slot timing. Build all vectors before starting the DUT."""
from dataclasses import dataclass

from .. import INPUTS, OUTPUTS
from .jobs import JOBS, IMAGE, word

IDLE = dict.fromkeys(OUTPUTS, 0)
QUIET = dict.fromkeys(INPUTS, 0)


@dataclass(frozen=True)
class Origin:
    job: str
    burst: int
    beat: int


def address(channel, addr, ident, size):
    return {channel+pin: value for pin, value in dict(
        valid=1, addr=addr, id=ident, len=(size-1)//4, size=2, burst=1).items()}


def reads(ids, job, pair, offset):
    """Hold back R until both addresses, or deliberately delay the second AR."""
    count = len(pair)
    order = list(range(count))
    asked = 0
    served = [0]*count
    previous = 0
    for tick in range(64):
        pending = [i for i in order if i < asked and served[i]*4 < pair[i][2]]
        ship = job.mode == "early"
        delay = 4 if job.name == "turnaround" else 7
        ready = (tick == 0 or tick >= delay) if ship else tick not in (0, 2)
        pins = dict(arready=int(ready))
        master = dict(busy=1, rready=int(bool(pending)))
        if asked < count:
            src, _, size = pair[asked]
            master.update(address("ar", src, asked % ids, size))
        if job.cancel == "read" and sum(served) == 2:
            yield dict(rst=1), master, None
            return
        origin = None
        if pending and (ship or (asked == count and (tick+offset) % 5 != 0)):
            # Highest ready ID first. Interleave individual beats when possible.
            index = pending[0] if ids == 1 or len(pending) == 1 else 1-previous
            beat = served[index]
            src, _, size = pair[index]
            last = (beat+1)*4 >= size
            origin = Origin(job.name, offset+index, beat)
            err = job.read_error == (origin.burst, beat)
            pins.update(rvalid=1, rid=index % ids, rdata=word(IMAGE, src+4*beat),
                        rlast=int(last), rresp=2 if err else 0)
            previous = index
            served[index] += 1
        if asked < count and ready:
            asked += 1
        yield pins, master, origin
        if all(served[i]*4 >= pair[i][2] for i in order):
            return
    raise ValueError(f"{job.name} target schedule failed to drain reads")


def writes(ids, job, pair, offset):
    """Independent AW and W grants. B returns old slots only, in configurable order."""
    count = len(pair)
    addresses, words, beat = 0, 0, 0
    received = set()
    for tick in range(64):
        early = job.mode == "early"
        if job.mode == "data_first":
            awready, wready = tick >= 8, True
        elif job.mode == "address_first":
            awready, wready = True, tick >= 3
        elif early:
            delay = 5 if job.name == "turnaround" else 9
            awready, wready = tick == 0 or tick >= delay, tick != 1
        else:
            awready, wready = tick != 1, (tick+offset) % 4 != 3
        pins = dict(awready=int(awready), wready=int(wready))
        available = sorted(set(range(min(addresses, words))) - received)
        master = dict(busy=1, bready=int(bool(available)))
        if addresses < count:
            _, dst, size = pair[addresses]
            master.update(address("aw", dst, addresses % ids, size))
        if words < count:
            src, _, size = pair[words]
            useful = min(4, size-4*beat)
            master.update(wvalid=1, wdata=word(IMAGE, src+4*beat),
                          wstrb=(1 << useful)-1, wlast=int(4*(beat+1) >= size))
        if ((job.cancel == "partial" and beat == 2)
                or (job.cancel == "unaddressed" and words == 1 and beat == 1)
                or (job.cancel == "response" and len(available) == 2)):
            yield dict(rst=1), master, None
            return
        origin = None
        if available and (early or (min(addresses, words) == count and tick % 3 != 0)):
            index = available[-1] if ids == 2 else available[0]
            origin = Origin(job.name, offset+index, 0)
            pins.update(bvalid=1, bid=index % ids, bresp=3 if job.write_error == origin.burst else 0)
            received.add(index)
        if awready and addresses < count:
            addresses += 1
        if wready and words < count:
            if master["wlast"]:
                words += 1
                beat = 0
            else:
                beat += 1
        yield pins, master, origin
        if len(received) == count:
            return
    raise ValueError(f"{job.name} target schedule failed to drain writes")


def command(ids, job):
    src, dst, length = job.command()
    yield dict(start=1, src=src, dst=dst, length=length), {}, None
    segments = job.segments()
    for offset in range(0, len(segments), 2):
        pair = segments[offset:offset+2]
        yield from reads(ids, job, pair, offset)
        if job.cancel == "read":
            return
        if job.read_error and job.read_error[0] < offset+2:
            break
        yield from writes(ids, job, pair, offset)
        if job.cancel:
            return
        if job.write_error is not None and job.write_error < offset+2:
            break
    terminal = dict(done=int(not job.fails), error=int(job.fails), irq=1)
    for ack in (0, 0, 1):
        yield dict(ack=ack), terminal, None


def timeline(ids):
    if ids not in (1, 2):
        raise ValueError("expected one or two IDs")
    cycles = [(dict(rst=1), {}, None)]
    for job in JOBS:
        cycles.extend(command(ids, job))
        cycles.append(({}, {}, None))
    # All DUT outputs are registered-state observations. This remains a
    # prediction even at reset: the old offer is visible until the active edge.
    rows, origins = [], []
    for i, (pins, before, origin) in enumerate(cycles):
        after = cycles[i+1][1] if i+1 < len(cycles) else {}
        rows.append((QUIET | pins, IDLE | after, IDLE | before))
        origins.append(origin)
    return rows, origins


def suite(ids):
    return timeline(ids)[0]


VECTORS = {
    1: "ae6c91f529e39291875f134c66cb6b5b801436288e41b5582c8a7aa1eb4bf800",
    2: "e66509c9ac6c703c338b97f39d84b59881c6a49b59479c593a032cbe4fc53ec5",
}
