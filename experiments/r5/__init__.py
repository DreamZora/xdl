"""R5.1 ordered, cycle-independent comparison for the R6a.2 firmware pair."""
from dataclasses import dataclass
from itertools import zip_longest

from ..mcu import audit, uart
from ..stage8b.system import FORWARD, mcu

# Each transfer is (operation, byte address, write strobe, data, response).
# Only this decoder needs to know AXI. The endpoint and architectural
# projections below accept completed transfers from a different decoder.
RETIRE = ("pc", "insn", "next_pc", "rd_we", "rd", "rd_data",
          "mem_addr", "rmask", "wmask", "mem_data", "fault", "csr_read", "csr_write")
STATE = ("mstatus", "mie", "mtvec", "mscratch", "mepc", "mcause", "mtval")


@dataclass(frozen=True)
class Event:
    sample: int
    kind: str
    payload: tuple

    def key(self):
        return self.kind, self.payload


@dataclass(frozen=True)
class Trace:
    events: tuple[Event, ...]
    tx: tuple[int, ...]
    rom: bytes
    ram: bytes


def axi(rows):
    """Preserve the order at the CPU response boundary, including reads."""
    done = []
    for n, (inputs, post, pre) in enumerate(rows, 1):
        if any(inputs["m1_"+k] for k in FORWARD) or any(
                pins["m1_rvalid"] or pins["m1_bvalid"] for pins in (pre, post) if pins):
            raise ValueError(f"sample {n}: second master is not idle")
        if inputs["rst"]:
            if n != 1:
                raise ValueError(f"sample {n}: unexpected reset")
            continue
        for ch in ("r", "b"):
            if pre[f"m0_{ch}valid"] and pre[f"m0_{ch}ready"]:
                done.append(n)
    # Reuse the protocol checker for paired AW/W, outstanding depth, stable
    # payload, response ancestry and the instruction protection bit.
    return dict(zip(done, audit._transactions("m0", rows), strict=True))


def axi_stores(rows):
    """The existing fabric accepts both write beats together at the RAM."""
    stores = {}
    for n, (pins, _, pre) in enumerate(rows, 1):
        if pins["rst"]:
            continue
        address = pre["s1_awvalid"] and pre["s1_awready"]
        data = pre["s1_wvalid"] and pre["s1_wready"]
        if address != data:
            raise ValueError(f"sample {n}: unpaired RAM write")
        if address:
            stores[n] = (pre["s1_awaddr"], pre["s1_wstrb"], pre["s1_wdata"])
    return stores


def _ordered(rows, completed, stores):
    pending, writes = dict(completed), dict(stores)
    for n, (pins, post, pre) in enumerate(rows, 1):
        if pins["rst"]:
            continue
        if pre["psel"] and pre["penable"] and pre["pready"]:
            write = pre["pwrite"]
            # Read post-state only for the addressed device. Unrelated
            # time-dependent line levels are checked by the local clock model.
            field = {0x1078: "irq_active", 0x1090: "msip", 0x1004: "uart_irq"}.get(pre["paddr"])
            yield Event(n, "apb", ("W" if write else "R", pre["paddr"], pre["pstrb"],
                                   pre["pwdata" if write else "prdata"], 2*pre["pslverr"],
                                   post[field] if field else None))
        if n in writes:
            yield Event(n, "store", writes.pop(n))
        if n in pending:
            yield Event(n, "transfer", pending.pop(n))
        if pre["trap"] or pre["retire"]:
            if pre["trap"] != pre["interrupt"] or pre["trap"] == pre["retire"]:
                raise ValueError(f"sample {n}: unexpected trap or simultaneous retirement")
            state = tuple(post[k] for k in STATE)
            if pre["trap"]:
                yield Event(n, "interrupt", (pre["pc"],) + state)
            else:
                yield Event(n, "commit", tuple(pre[k] for k in RETIRE) + state)
    if pending or writes:
        raise ValueError(f"unmatched transfers at {sorted(pending.keys() | writes.keys())}")


def capture(rows, completed, stores, *, rom, ram):
    """rows ends at firmware exit. The terminal scan is supplied separately."""
    return Trace(tuple(_ordered(rows, completed, stores)), tuple(uart.decode(rows)), rom, ram)


def native(rows, samples):
    """Project original NativeMcu observations without consuming the scan as CPU work."""
    body, scan = rows[:samples], rows[samples:]
    if len(body) != samples or len(scan) != mcu.SIZE//4:
        raise ValueError("incomplete execution or scan")

    def block(pin):
        return b"".join(post[pin].to_bytes(4, "little") for _, post, _ in scan)

    return capture(body, axi(body), axi_stores(body), rom=block("probe_rom"), ram=block("probe_ram"))


def compare(expected, actual):
    """Only event timestamps may vary. Report both physical locations."""
    for i, (want, got) in enumerate(zip_longest(expected.events, actual.events), 1):
        if want is None or got is None or want.key() != got.key():
            raise ValueError(f"event {i}: expected {want}, observed {got}")
    if expected.tx != actual.tx:
        raise ValueError(f"UART TX: expected {expected.tx}, observed {actual.tx}")
    for kind in ("rom", "ram"):
        for i, (want, got) in enumerate(zip_longest(getattr(expected, kind), getattr(actual, kind))):
            if want != got:
                raise ValueError(f"{kind} byte {i}: expected {want}, observed {got}")
