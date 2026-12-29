"""Independent expectations for memory, AXI, restart and both queue endpoints."""

from ...mcu.audit import _equal
from ...r8 import firmware as fw, generate, system
from ...r8.firmware.audit import audit, physical_writes
from ...r8.hardware import pins
from .external import wires
from .project import ARGS, DMA

SOURCE = [fw.FIRST + 0x01010101 * i for i in range(64)]
DEST = SOURCE[:63] + [(fw.base.GUARD & ~255) | (SOURCE[-1] & 255)]
READS = [(fw.DST + i*4, value) for i, value in enumerate(DEST)]
MESSAGE = b"\xa5" + (sum(DEST) & 0xffffffff).to_bytes(4, "little")
WIDTHS = pins.OUTPUTS | generate.PROBES | DMA


def apply(sample, n, pad, *, reset=False, scan=None):
    serial = 0 if 5500 <= n < 15000 else ((n+1)//2) % 2
    return sample(dict(sys_clk=n & 1, io_clk=serial, gpio_i=pad, rst_n=int(n > 0 and not reset),
                       scan=int(scan is not None), scan_addr=scan or 0))


def capture(compiler, work):
    trace = system.Capture()
    pad = 0
    with system.events(compiler, work, ARGS) as sample:
        for n in range(pins.STEPS + 1):
            row = apply(sample, n, pad)
            if row.keys() != WIDTHS.keys() or any(
                    not isinstance(v, int) or not 0 <= v < 1 << WIDTHS[k] for k, v in row.items()):
                raise ValueError(f"unknown or invalid output at event {n}")
            pad = row["gpio_o"] & row["gpio_oe"]
            trace.external.append("".join(str(row[k]) for k in pins.OUTPUTS))
            if n % 2 == 0:
                trace.pre.append(row)
        for index in range(256):
            row = apply(sample, pins.STEPS, pad, scan=index)
            trace.ram.append(row["probe_ram"])
            trace.rom.append(row["probe_rom"])
    return trace


def dma(pre):
    # The copy engine can stage at most four beats. The final partial word
    # still takes a complete read, and the B response is distinct from WLAST.
    def transfers(channel, suffixes):
        result = []
        stalled = None
        for n, row in enumerate(pre):
            prefix = "d_" + channel
            request = tuple(row[prefix + name] for name in suffixes)
            valid = row[prefix + "valid"]
            if stalled is not None:
                _equal(f"sample {n} stalled {channel}", (valid, request), (1, stalled))
            if valid and row[prefix + "ready"]:
                result.append((n, request))
                stalled = None
            elif valid:
                stalled = request
        _equal(f"{channel} pending", stalled, None)
        return result

    ar = transfers("ar", ["addr", "id", "size", "len", "burst"])
    aw = transfers("aw", ["addr", "id", "size", "len", "burst"])
    reads = transfers("r", ["data", "id", "resp", "last"])
    writes = transfers("w", ["data", "strb", "last"])
    replies = transfers("b", ["id", "resp"])
    grants = [n for n, p in physical_writes(pre) if p["grant_dma"]]
    _equal("DMA handshakes", tuple(map(len, [ar, aw, reads, writes, replies, grants])),
           (16, 16, 64, 64, 16, 64))
    for i in range(16):
        label = f"burst {i}"
        _equal(label + " AR", ar[i][1], (fw.SRC + i*16, 0, 2, 3, 1))
        _equal(label + " AW", aw[i][1], (fw.DST + i*16, 0, 2, 3, 1))
        _equal(label + " B", replies[i][1], (0, 0))
        if i and replies[i-1][0] >= ar[i][0]:
            raise ValueError(label + " started before prior B")
        for j in range(4*i, 4*i+4):
            last = int(j % 4 == 3)
            _equal(f"sample {reads[j][0]} R", reads[j][1], (SOURCE[j], 0, 0, last))
            _equal(f"sample {writes[j][0]} W", writes[j][1], (SOURCE[j], 1 if j == 63 else 15, last))
            if not (ar[i][0] < reads[j][0] < aw[i][0] <= writes[j][0] < grants[j] < replies[i][0]):
                raise ValueError(f"DMA beat {j} not ordered")
    return dict(ar=len(ar), aw=len(aw), r=len(reads), w=len(writes), b=len(replies),
                last_w=writes[-1][0], last_store=grants[-1], last_b=replies[-1][0])


def inspect(trace, mode, rom, *, mask=0):
    pre = trace.pre
    _equal("independent report bytes", MESSAGE.hex(), "a5e00dfc44")
    cpu = audit(pre, rom=rom, tx=MESSAGE, report_reads=READS)
    _equal("source stores", cpu["source_stores"], 4 if mode == "handoff" else 1)
    bus = dma(pre)
    shadow, enabled = system.write_history(pre)
    _equal("DMA bytes", enabled[1], 253)
    _equal("RAM from strobes", shadow, fw.expected())
    _equal("RAM scan", system.words(trace.ram), shadow)
    _equal("ROM scan", system.words(trace.rom), rom)
    pushes = cpu["push_at"]
    busy = [n for n, p in enumerate(pre) if p["cfg_arvalid"] and p["cfg_araddr"] == fw.UART
            and p["cfg_arready"] and pre[n+1]["cfg_rdata"] == 0]
    if not (5500 <= 2*pushes[0] < 2*pushes[3] < 15000 <= 2*pushes[4] and busy
            and pushes[3] < busy[0] <= busy[-1] < pushes[4]):
        raise ValueError(f"missing fifth-byte backpressure: {pushes}, waits {busy[:4]}")
    external = wires(trace.external, bytes(value ^ mask for value in MESSAGE))
    return dict(cpu=cpu, dma=bus, pins=external, busy_polls=len(busy), report_reads=len(READS),
                ram_scan_words=len(trace.ram), rom_scan_words=len(trace.rom),
                cpu_bytes=enabled[0], dma_bytes=enabled[1], event_count=len(trace.external))


def interrupt_write(compiler, work):
    """Assert reset on the would-be seventh DMA store, after W handshook."""
    pad = accepted = landed = 0
    with system.events(compiler, work, ARGS) as sample:
        for n in range(4000):
            p = apply(sample, n, pad)
            pad = p["gpio_o"] & p["gpio_oe"]
            if n % 2:
                continue
            if p["wr_fire"] and p["grant_dma"]:
                _equal("scheduled DMA address", p["grant_addr"], fw.DST + 4*landed)
                if landed == 6:
                    break
                landed += 1
            accepted += p["d_wvalid"] & p["d_wready"]
        else:
            raise ValueError("did not reach interrupted write")
        _equal("accepted W before reset", accepted, 7)
        apply(sample, n+1, pad, reset=True)
        apply(sample, n+2, 0, reset=True)
        # Read the entire destination before any restarted CPU can overwrite it.
        scan = [apply(sample, n+2, 0, reset=True, scan=(fw.DST-fw.DATA)//4+i)["probe_ram"]
                for i in range(64)]
        _equal("interrupted DMA destination", scan, SOURCE[:landed] + [fw.base.GUARD]*(64-landed))
        for k in range(n+3, n+203):
            p = apply(sample, k, 0)
            if not k % 2:
                _equal("old work after reset", (p["irq"], p["cause"], p["wr_fire"]), (0, 0, 0))
                if p["retire"]:
                    _equal("restarted PC", p["pc"], fw.BASE)
                    return dict(accepted=accepted, landed=landed, canceled=accepted-landed,
                                reset_event=n+1, restart_retire_event=k, destination_scan=len(scan))
        raise ValueError("no retirement after external reset")
