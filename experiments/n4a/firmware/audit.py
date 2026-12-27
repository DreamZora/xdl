"""RV32 retirement and AXI transaction oracle, independent of the DUT schedule."""
from struct import pack, unpack_from

from ...mcu.core import Processor
from .. import layout
from . import BASE, DEVICE, EXIT, FINISH, RAM, UART, image

FIELDS = ("pc", "insn", "next_pc", "rd_we", "rd", "rd_data",
          "mem_addr", "rmask", "wmask", "mem_data")


def _operations(busy, uart_wait):
    """Expected local accesses. Reads return full bus words, even for an LBU."""
    initial = layout.initial()
    for task, job in enumerate(layout.JOBS, 1):
        offset = (task-1)*2048
        yield "W", DEVICE+12, 15, task
        yield "R", DEVICE+12, 15, task
        for source, target, n, values in ((64, 0x100, 189, job.pixels), (256, 0x200, 135, job.weights)):
            if initial[offset+source:offset+source+n] != pack(f"<{n}b", *values):
                raise ValueError(f"{job.name} source bytes at RAM offset {offset+source:#x}")
            for i in range(0, n, 4):
                at = offset + source + i
                word, = unpack_from("<I", initial, at)
                mask = 1 if n-i == 1 else 15
                yield "R", RAM+at, mask, word
                yield "W", DEVICE+target+i, mask, word & ((1 << (8*min(n-i, 4))) - 1)
        yield "W", DEVICE, 15, 1
        for _ in range(busy[task-1]):
            yield "R", DEVICE+4, 15, 1
        yield "R", DEVICE+4, 15, 2
        yield "R", DEVICE+8, 15, task
        yield "R", DEVICE+16, 15, task
        for i, value in enumerate(job.sums):
            yield "R", DEVICE+0x400+i*4, 15, value & 0xffffffff
            yield "W", RAM+offset+0x200+i*4, 15, value & 0xffffffff
        for i, value in enumerate(job.quantized):
            lane = i % 4
            yield "R", DEVICE+0x800+i*4, 15, value & 255
            yield "W", RAM+offset+0x500+i, 1 << lane, (value & 255) << (8*lane)
        yield "W", DEVICE, 15, 2
        yield "R", DEVICE+4, 15, 0
        for _ in range(uart_wait[task-1]):
            yield "R", UART+8, 15, 0
        yield "R", UART+8, 15, 1
        yield "W", UART, 1, 48+task
    yield "W", EXIT, 15, 1


def _check_ram(actual):
    want = layout.expected()
    if len(actual) != len(want):
        raise ValueError(f"expected {len(want)} RAM bytes, got {len(actual)}")
    for i, (got, byte) in enumerate(zip(actual, want)):
        if got != byte:
            raise ValueError(f"RAM {RAM+i:#x}: expected {byte:#04x}, got {got:#04x}")


class _Program(Processor):
    """Use R4c's instruction decoder with ordered, untimed device responses."""

    def __init__(self, busy, uart_wait):
        self.operations = _operations(busy, uart_wait)
        self.rom, self.ram = image(), bytearray(layout.initial())
        self.transfers = []
        super().__init__()

    def _transfer(self, op, addr, mask=15, data=0):
        yield from ()  # Bus wait cycles are checked separately on the live pins.
        if op == "F":
            if not BASE <= addr <= BASE+len(self.rom)-4:
                raise ValueError(f"fetch outside ROM at {addr:#x}")
            self.pc = addr
            word, = unpack_from("<I", self.rom, addr-BASE)
        else:
            expected = next(self.operations, None)
            if (not expected or expected[:3] != (op, addr, mask)
                    or (op == "W" and data != expected[3])):
                raise ValueError(f"firmware PC {self.pc:#x}: expected {expected}, "
                                 f"got {op} {addr:#x} mask={mask} data={data:#x}")
            word = expected[3]
            if op == "W" and RAM <= addr < RAM+len(self.ram):
                base = (addr & ~3) - RAM
                for lane, byte in enumerate(word.to_bytes(4, "little")):
                    if mask & (1 << lane):
                        self.ram[base+lane] = byte
        self.transfers.append((op, addr & ~3, mask if op == "W" else 0, word, 0))
        return 0, word

    def run(self):
        commits = []
        # 512 accelerator and 16 UART polls per task, each retry <= 5 insns.
        for _ in range(40000):
            pins = self.outputs()
            if pins["fault"]:
                raise ValueError(f"firmware PC {pins['pc']:#x}: fault {pins['fault']}")
            if pins["retire"]:
                commits.append({field: pins[field] for field in FIELDS})
                if pins["pc"] == FINISH:
                    if next(self.operations, None) is not None:
                        raise ValueError("early firmware exit")
                    _check_ram(self.ram)
                    return commits, self.transfers, bytes(self.ram)
            self.step({"rst": 0})
        raise ValueError("firmware failed to retire EXIT")


def trace(busy=(1, 1), uart_wait=(0, 0)):
    """Generate commits, AXI transfers (including fetches) and the final RAM."""
    for name, delays, limit in (("accelerator", busy, 512), ("UART", uart_wait, 16)):
        if len(delays) != 2 or any(type(n) is not int or not 0 <= n < limit for n in delays):
            raise ValueError(f"{name} needs two wait counts in 0..{limit-1}")
    return _Program(busy, uart_wait).run()


def _delays(rows, pc, waiting):
    # Only variable in an otherwise fixed transaction stream. Wrong values,
    # extra polls and wrong PCs remain visible in the full comparison.
    counts = [0, 0]
    task = 0
    for row in rows:
        if row.get("pc") == pc and task < 2:
            if row.get("mem_data") == waiting:
                counts[task] += 1
            else:
                task += 1
    return counts


def _address(addr):
    for start, kind in ((DEVICE+0x400, "INT32"), (DEVICE+0x800, "INT8")):
        if start <= addr < start+700:
            index = (addr-start)//4
            pos, ch = divmod(index, 5)
            return (f"{addr:#x} {kind}[{index}] y={pos//7} x={pos%7} channel={ch} "
                    f"mb={pos//4} nb={ch//4}")
    return f"{addr:#x}"


def check(commits, transfers=None, ram=None):
    """Compare retired Core32 outputs and optional R4c-compatible AXI tuples."""
    rows = list(commits)
    busy = _delays(rows, BASE+0x158, 1)
    wait = _delays(rows, BASE+0x23c, 0)
    expected, bus, _ = trace(busy, wait)
    observed = None if transfers is None else iter(transfers)
    offset = 0
    task = 0
    for n, want in enumerate(expected, 1):
        addr = want["mem_addr"]
        if addr == DEVICE+12 and want["wmask"]:
            task = want["mem_data"]
        label = f"job {task} commit {n} PC {want['pc']:#x} address {_address(addr)}"
        if n > len(rows):
            raise ValueError(f"{label}: missing retirement")
        got = rows[n-1]
        if got.get("fault", 0) or not got.get("retire", 1):
            raise ValueError(f"{label}: expected successful retirement")
        count = 1 + int(bool(want["rmask"] or want["wmask"]))
        if observed is not None:
            for i in range(offset, offset+count):
                actual = next(observed, None)
                if actual is None or tuple(actual) != bus[i]:
                    raise ValueError(f"{label}: AXI transfer {i+1} expected {bus[i]}, got {actual}")
        offset += count
        for key in FIELDS:
            if got.get(key) != want[key]:
                raise ValueError(f"{label}: {key} expected {want[key]}, got {got.get(key)}")
    if len(rows) != len(expected):
        raise ValueError(f"unexpected retirement {len(expected)+1} after exit")
    if observed is not None and any(True for _ in observed):
        raise ValueError("unexpected AXI transfer after exit")
    if ram is not None:
        _check_ram(ram)
    return dict(commits=len(rows), transfers=len(bus), busy=busy, uart_wait=wait,
                uart=[49, 50], results=700, exit=1)
