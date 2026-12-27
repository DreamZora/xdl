"""Replay the M-mode CPU from live downstream responses and audit its software."""
from collections import deque
from struct import unpack_from

from ...interconnect.generate import FORWARD, REVERSE
from ...interrupts.bus import retired_accesses
from ...interrupts.core import Processor
from ...interrupts.generate import OBSERVED
from ...machine.local import MRET
from ...mcu.audit import _equal
from ...n4a import layout
from ...r5.retirement import _commit
from ...r6c.cpu.transfers import _done, _request, _response
from . import CONTROL, EXIT, FINISH, RAM, UART, WORK, image


class _Core(Processor):
    """Expose the issue/wait phases of the independent R6a instruction model."""

    def _reset(self):
        self.wait = False
        super()._reset()

    def _transfer(self, op, addr, mask=15, data=0):
        stream = super()._transfer(op, addr, mask, data)
        self.offer = op, addr, mask, data if op == "W" else 0
        yield next(stream)
        self.offer = None
        self.wait = True
        result = yield from stream
        self.wait = False
        return result

    def compare(self, label, pins):
        busy, done, error = pins["busy"], pins["done"], pins["error"]
        if busy + done + error > 1:
            raise ValueError(f"{label}: conflicting device states")
        self.pending = (done | error) << 11
        _equal(label+" IRQ", (pins["irq"], pins["meip"]), (done | error, done | error))
        model = self.outputs()
        for k in OBSERVED:
            _equal(label+" "+k, pins[k], model[k])
        for k in FORWARD:
            _equal(label+" m0_"+k, pins["m0_"+k], model[k])
        # A taken interrupt suppresses a fresh local fetch in this cycle.
        offer = self.offer if not model["trap"] else None
        op, addr, mask, data = offer or ("", 0, 0, 0)
        read = pins["m0_rvalid"] and model["rready"]
        write = pins["m0_bvalid"] and model["bready"]
        local = dict(req_ready=int(not self.wait), rsp_ready=int(self.wait),
                     req_valid=int(bool(offer)), fetch=int(op == "F"), write_en=int(op == "W"),
                     size_code=2 if offer else 0, strb=mask, addr=addr, req_data=data,
                     rsp_valid=read or write, rsp_data=pins["m0_rdata"] if read else 0,
                     rsp_error=0)
        for k, value in local.items():
            _equal(label+" local_"+k, pins["local_"+k], value)
        return busy + 2*done + 4*error


def _events(rows, rom):
    """One reset, no discarded fetches, every response owned by one retirement."""
    if len(rows) < 2 or rows[0][2] is not None:
        raise ValueError("missing reset or execution")
    _equal("reset", [i for i, (ins, _, _) in enumerate(rows, 1) if ins["rst"]], [1])
    bus = _done(rows, "m0")
    core = _Core()
    regs = [0]*32
    status = core.compare("reset", rows[0][1])
    _equal("device reset", status, 0)
    pending, events, entries, returns = [], [], [], []
    active = status_read = None
    retired = 0
    for n, (_, post, pre) in enumerate(rows[1:], 2):
        label = f"sample {n}"
        _equal(label+" continuity", core.compare(label+" pre", pre), status)
        if pre["local_req_valid"]:
            _equal(label+" outstanding", active, None)
            active = _request(label, pre, post)
        if pre["m0_arvalid"] and pre["m0_arready"] and pre["m0_araddr"] == CONTROL:
            status_read = status  # AR samples the old status even if DMA finishes on this edge.
        if n in bus:
            if not active:
                raise ValueError(f"{label}: response without local request")
            _response(label, active, pre, bus[n], rom)
            if active[:2] == ("R", CONTROL):
                _equal(label+" sampled status", bus[n][3], status_read)
                status_read = None
            pending.append(bus[n])
            active = None
        if pre["interrupt"]:
            _equal(label+" IRQ boundary", (pending, active), ([], None))
            entries.append(n)
            events.append(("IRQ", status))
        if pre["retire"]:
            retired += 1
            # Recompute writeback, branches and addresses from the retired
            # register file separately from the cycle-by-cycle CPU model.
            _commit(label, pre, regs)
            expected = retired_accesses(n, pre, rom, regs)
            if len(expected) == 2:
                op, addr, _, data, _ = expected[-1]
                events.append((op, addr, data))
            if pre["insn"] == MRET:
                returns.append(n)
                events.append(("MRET",))
            _equal(f"{label} PC {pre['pc']:#x} transactions", pending, expected)
            pending.clear()
        core.step(dict(rst=0, **{k: pre["m0_"+k] for k in REVERSE}))
        status = core.compare(label+" post", post)
    _equal("final transfers", (pending, active), ([], None))
    last = rows[-1][2]
    _equal("exit", (last["retire"], last["pc"], last["mem_addr"], last["mem_data"], status),
           (1, FINISH, EXIT, 1, 0))
    return events, dict(retired=retired, local=len(bus), irq_count=len(entries), irq_at=entries,
                        mret_count=len(returns), mret_at=returns)


def _program(events, profile):
    """Separate IRQ service from the interrupted read/add/write sequence."""
    interrupt = profile.startswith("irq")
    retry = profile.endswith("_retry")
    expected = [4, 2, 2] if retry else [2, 2]
    main, incoming = deque(), deque(events)
    services, starts = [], 0
    start = ("W", CONTROL, 1)
    ack = ("W", CONTROL, 2)
    idle = ("R", CONTROL, 0)
    while incoming:
        event = incoming.popleft()
        if event[0] == "IRQ":
            _equal("IRQ after start", starts, len(services)+1)
            _equal("interrupt mode", interrupt, True)
            status = event[1]
            for item in (("R", CONTROL, status), ack, idle, ("MRET",)):
                _equal(f"IRQ {starts}", incoming.popleft() if incoming else None, item)
            services.append(status)
        else:
            starts += int(event == start)
            main.append(event)
    _equal("start count", starts, len(expected))
    _equal("IRQ results", services, expected if interrupt else [])

    operations = len(main)

    def take(item):
        _equal(f"job {job} operation {operations-len(main)+1}",
               main.popleft() if main else None, item)

    before, after = layout.initial(), layout.expected()
    loops = []
    for job in (1, 2):
        offset = 2048*(job-1)
        base, work = RAM+offset, RAM+offset+WORK
        original, = unpack_from("<I", before, offset+WORK)
        take(("W", CONTROL+4, base))
        take(("R", CONTROL+4, base))
        take(("R", work, original))
        value = original
        for result in ([4, 2] if retry and job == 1 else [2]):
            take(start)
            iterations = 0
            while main and main[0][:2] == ("R", work):
                iterations += 1
                take(("R", work, value))
                value = (value+1) & 0xffffffff
                take(("W", work, value))
                take(("R", UART+8, 1))
                if not interrupt:
                    if main and main[0] == ("R", CONTROL, result):
                        break
                    take(("R", CONTROL, 1))
            if not 1 <= iterations <= 512:
                raise ValueError(f"job {job}: invalid number of work loops {iterations}")
            loops.append(iterations)
            if not interrupt:
                take(("R", CONTROL, result))
                take(ack)
                take(idle)
        take(("W", work, original))
        for at in (0x200, 0x4b8, 0x500, 0x5ac):
            take(("R", base+at, unpack_from("<I", after, offset+at)[0]))
        take(("R", UART+8, 1))
        take(("W", UART, 48+job))
    take(("R", UART+8, 1))
    take(("W", EXIT, 1))
    _equal("trailing operations", list(main), [])
    return dict(services=expected, starts=starts, loops=loops, scratch=sum(loops),
                polls=0 if interrupt else sum(loops), uart=[49, 50], exit=1)


def check(rows, profile):
    """Check reset through EXIT, excluding the separate reset-time RAM scan."""
    events, report = _events(rows, image(profile))
    return report | _program(events, profile)
