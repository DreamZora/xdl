"""CoreAxi and a competing test master. Derive traffic from R4a commit contracts."""
from hashlib import sha256
from struct import unpack_from

from ..axi_lite import cpu, protocol
from ..rv32 import contract
from ..rv32.contract import BASE, DATA
from ..rv32.core.live import commit
from .model import DEVICE, MASTER, Fabric

WINDOWS = [(0x80000000, 256), (0x80000100, 256), (0x1000, 16)]
SCRATCH = 0x800001FC  # last RAM word
HOLE = 0x80000200
PROGRAMS = {p.name: p for p in cpu.programs() if p.name in ("sum", "mmio", "fetch_decerr")}
TRACE = tuple(pin for pin in cpu.OUTPUTS if pin not in MASTER)


def _prefix(port, pins):
    return {port + "_" + name: val for name, val in pins.items()}


def _port(port, pins):
    prefix = port + "_"
    return {key[len(prefix):]: val for key, val in pins.items() if key.startswith(prefix)}


def _transfer(bus, port, op, addr, mask, value, resp, delay=0):
    """Single outstanding. A drained inbox must accept the whole next request."""
    if op == "W":
        request = dict(awvalid=1, awaddr=addr & ~3, wvalid=1, wdata=value, wstrb=mask)
        needs, ch = ("aw", "w"), "b"
    else:
        request = dict(arvalid=1, araddr=addr & ~3, arprot=4 if op == "F" else 0)
        needs, ch = ("ar",), "r"
    if not all(bus.outputs()[port + "_" + c + "ready"] for c in needs):
        raise ValueError(f"{port}: next {op} request blocked after draining")
    yield request
    for _ in range(delay):
        yield {}
    while not bus.outputs()[port + "_" + ch + "valid"]:
        yield {ch + "ready": 1}
    reply = _port(port, bus.outputs())
    if reply[ch + "resp"] != resp or (ch == "r" and reply["rdata"] != value):
        raise ValueError(f"{port} {op} {addr:#x}: unexpected response {reply}")
    yield {ch + "ready": 1}


def _processor(bus, plan):
    # Keep the independently audited local issue, decode, execute and commit
    # cycles. Replace just the AXI beats with variable-latency transfers.
    cursor = 0
    for e in plan.events:
        for _, pins in plan.pins[cursor:e["issue"]]:
            yield pins
        yield from _transfer(bus, "m0", e["op"], e["addr"], e["mask"], e["value"], e["resp"])
        cursor = e["completed"]
    for _, pins in plan.pins[cursor:-1]:
        yield pins


def _peer(bus, p):
    # CPU first fetch coincides with our first read. In the MMIO run let
    # the CPU take the first grant, then tie with its *second* fetch.
    second = p.name == "mmio"
    for _ in range(10 if second else 1):
        yield {}
    offset = 4 if second else 0
    yield from _transfer(bus, "m1", "R", BASE + offset, 15,
                         unpack_from("<I", p.image, offset)[0], 0)
    if p.name == "fetch_decerr":
        return
    sentinel = 0x55AA55AA if p.name == "sum" else 0
    for op, addr, mask, data, resp in (
        ("W", BASE, 15, 0xDEADBEEF, 2),    # ROM write rejected
        ("R", BASE, 15, unpack_from("<I", p.image)[0], 0),
        ("W", SCRATCH, 5, 0x99335511, 0),
        ("W", SCRATCH, 10, 0xAA007700, 0),
        ("R", SCRATCH, 15, 0xAA337711, 0),
        ("R", DATA + 4, 15, sentinel, 0),
        ("W", 0x1008, 15, 7, 2),
        ("R", 0x1008, 15, 0, 2),
        ("R", HOLE, 15, 0, 3),
        ("W", HOLE, 15, 0xBAD, 3),
    ):
        yield from _transfer(bus, "m1", op, addr, mask, data, resp, delay=6)


class Targets(cpu.Memory):
    """The fabric serializes target service. Keep exactly one AXI reply."""
    slot = None

    def access(self, n, op, addr, mask=15, data=0):
        base, size = WINDOWS[self.slot]
        if not base <= addr < base + size:
            raise ValueError(f"sample {n}: misrouted {addr:#x} to s{self.slot}")
        if self.slot == 0 and op == "W":
            self.reply = ("b", 2, 0)
            self.events.append((n, op, addr, mask, data, 2))
        else:
            super().access(n, op, addr, mask, data)

    def inputs(self, n):
        pins = {}
        for slot in range(3):
            ready = dict(awready=int(n % 3 != 0), wready=int(n % 4 != 0), arready=int(n % 4 != 0))
            values = dict.fromkeys(DEVICE, 0) | ready
            if slot == self.slot and self.reply:
                ch, code, data = self.reply
                values.update({ch + "valid": 1, ch + "resp": code, "rdata": data})
            pins.update(_prefix(f"s{slot}", values))
        return pins

    def observe(self, n, pins):
        for slot in range(3):
            bus = _port(f"s{slot}", pins)
            if any(bus[ch + "valid"] for ch in protocol.PAYLOAD):
                if self.slot not in (None, slot):
                    raise ValueError(f"sample {n}: two targets active")
                self.slot = slot
                self.step(n, bus)
                if self.aw is None and self.w is None and self.reply is None:
                    self.slot = None

    def finish(self, program):
        expected = bytearray(contract.FINAL if program.name == "sum"
                             else program.image.ljust(contract.SIZE, b"\0"))
        if program.name != "fetch_decerr":
            expected[508:512] = bytes.fromhex("11 77 33 aa")
        if self.ram != expected or self.slot is not None:
            raise ValueError(f"{program.name}: ROM/RAM mismatch or unfinished access")
        if (self.writes, self.clears, self.image) != ((3, 1, 0) if program.name == "mmio" else (0, 0, 0)):
            raise ValueError(f"{program.name}: wrong MMIO effects")
        return dict(rom_sha256=sha256(self.ram[:256]).hexdigest(),
                    ram_sha256=sha256(self.ram[256:512]).hexdigest(),
                    writes=self.writes, clears=self.clears, target_requests=len(self.events))


def _case(p):
    bus = Fabric(2, WINDOWS)
    plan = cpu.Schedule(p)
    core, peer = _processor(bus, plan), _peer(bus, p)
    targets = Targets(p)
    for n in range(2, 1000):
        active = next(core, None)
        debug = next(peer, None)
        cpu_pins = cpu.IDLE | (plan.pins[-1][1] if active is None else active)
        requests = _prefix("m0", {pin: cpu_pins[pin] for pin in MASTER})
        outputs = bus.outputs() | requests | {pin: cpu_pins[pin] for pin in TRACE}
        if active is None:
            if debug is not None:
                raise ValueError(f"{p.name}: test master has not drained")
            yield None, outputs
            return
        inputs = dict(rst=0) | targets.inputs(n) | _prefix("m1", dict.fromkeys(MASTER, 0) | (debug or {}))
        yield inputs, outputs
        targets.observe(n, inputs | outputs)
        bus.step(inputs | requests)
    raise ValueError(f"{p.name}: no completion within 999 samples")


def _rows():
    rows = []
    for p in PROGRAMS.values():
        trace = iter(_case(p))
        inputs, outputs = next(trace)
        reset = dict.fromkeys(inputs, 0) | {"rst": 1}
        rows.append((reset, outputs, rows[-1][1] if rows else outputs))
        for following, after in trace:
            rows.append((inputs, after, outputs))
            inputs, outputs = following, after
    return rows


def _audit(program, start, rows):
    """Match the ordered target log to actual owners, even on same-address reads."""
    targets = Targets(program)
    commits, pending, ties = [], {}, []
    counts = [0, 0]
    served = bypass = overlap = 0
    for n, (inputs, _, before) in enumerate(rows[1:], start + 1):
        if before["retire"]:
            commits.append(commit(len(commits), before))
        pins = inputs | before
        targets.observe(n, pins)
        for master in range(2):
            port = _port(f"m{master}", pins)
            if port["arvalid"] and port["arready"]:
                op = {4: "F", 0: "R"}[port["arprot"]]
                pending[master] = op, port["araddr"], 15, 0
            if port["awvalid"] and port["awready"]:
                if not (port["wvalid"] and port["wready"]):
                    raise ValueError(f"sample {n}: expected paired write")
                pending[master] = "W", port["awaddr"], port["wstrb"], port["wdata"]
        if len(pending) == 2:
            overlap += 1
            if pins["m0_arvalid"] and pins["m1_arvalid"] and pending[0][1] == pending[1][1]:
                ties.append(dict(accepted=n, addr=pending[0][1]))
        for master in range(2):
            port = _port(f"m{master}", pins)
            if not (port["bvalid"] or port["rvalid"]):
                continue
            ch = "b" if port["bvalid"] else "r"
            if master not in pending or (pending[master][0] == "W") != (ch == "b"):
                raise ValueError(f"sample {n}: stray m{master} {ch} response")
            op, addr, mask, data = pending[master]
            default = addr in (0, HOLE)
            if default:
                code, readback = 3, 0
            else:
                event = targets.events[served] if served < len(targets.events) else None
                if event is None or event[1:4] != (op, addr, mask) or (op == "W" and event[4] != data):
                    raise ValueError(f"sample {n}: m{master} {pending[master]} does not own {event}")
                readback, code = event[4:]
            if code != port[ch + "resp"] or (ch == "r" and readback != port["rdata"]):
                raise ValueError(f"sample {n}: m{master} wrong {ch} reply")
            if port[ch + "ready"]:
                if ties and "winner" not in ties[-1]:
                    ties[-1].update(winner=master, delivered=n)
                served += int(not default)
                bypass += int(default)
                counts[master] += 1
                del pending[master]
    contract.compare(program.commits, commits)
    fault = rows[-1][1]["fault"]
    stop = {"mmio": 5, "sum": 0, "fetch_decerr": 4}[program.name]
    if pending or served != len(targets.events) or fault != stop:
        raise ValueError(f"{program.name}: unfinished transfer or unexpected fault")
    if [tie.get("winner") for tie in ties] != [int(program.name == "mmio")]:
        raise ValueError(f"{program.name}: incorrect same-address tie {ties}")
    return dict(start=start, samples=len(rows), commits=len(commits), fault=fault,
                cpu=counts[0], peer=counts[1], default_errors=bypass,
                both_pending=overlap, same_address=ties[0], **targets.finish(program))


def audit(rows):
    starts = [i for i, (pins, _, _) in enumerate(rows) if pins["rst"]]
    if len(starts) != len(PROGRAMS) or starts[0] != 0:
        raise ValueError("expected one initial reset per program")
    for port in ("m0", "m1", "s0", "s1", "s2"):
        protocol.check(((dict(_port(port, i), rst=i["rst"]), _port(port, a), _port(port, b or {}))
                        for i, a, b in rows), single=True)
    return {p.name: _audit(p, i + 1, rows[i:j])
            for p, i, j in zip(PROGRAMS.values(), starts, starts[1:] + [len(rows)])}


def suite():
    rows = _rows()
    return rows, audit(rows)
