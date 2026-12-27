"""Trace checks use independent transactions and bytes, never cache hit or dirty pins."""
from collections import Counter
from hashlib import sha256
from struct import pack_into, unpack_from

from ...axi_lite import protocol
from ...conv.reference import convolve
from ...mcu.uart import decode
from ...n4a import layout
from ...r6c.arbiter import _shared
from ...r6c.arbiter.bus import Bus
from ...r6c.arbiter.effects import verify, word
from .. import firmware as fw
from ..arbiter import Commands, dma_traffic
from ..audit import _channels
from ..control import BASE, SIZE
from . import FAULTS, initial, program


def expected(mode):
    if mode not in FAULTS:
        return layout.expected()
    image = bytearray(initial())
    if mode == "stale-cpu":
        image[64:68] = layout.initial()[64:68]
    result = convolve("first", unpack_from("<189b", image, 64), unpack_from("<135b", image, 256))
    pack_into("<175i", image, 512, *result.sums)
    pack_into("<175b", image, 1280, *result.quantized)
    pack_into("<I", image, 0, 5)
    return bytes(image)


def scan(rows, mode, rom):
    if len(rows) != SIZE//4:
        raise ValueError("missing scan")
    final = expected(mode)
    for n, (p, a, b) in enumerate(rows):
        if not p["scan"] or not p["rst"] or p["scan_addr"] != n:
            raise ValueError(f"invalid scan at word {n}")
        for obs in b, a:
            if obs["probe_rom"] != unpack_from("<I", rom, n*4 % len(rom))[0]:
                raise ValueError(f"ROM at word {n}")
            if obs["probe_ram"] != word(final, BASE+n*4):
                raise ValueError(f"RAM at word {n}")
    return final


def transfers(body):
    """Associate each upper request with all completed bridge-side words."""
    local = lower = None
    beats = []
    for n, (_, _, b) in enumerate(body[1:], 2):
        for prefix in ("local_", "lower_"):
            if b[prefix+"req_valid"] and b[prefix+"req_ready"]:
                op = "F" if b[prefix+"fetch"] else "W" if b[prefix+"write_en"] else "R"
                addr = b[prefix+"addr"]
                req = (op, addr, b[prefix+"req_data"] if op == "W" else 0)
                if prefix == "local_":
                    if local or addr % 4 or b["local_size_code"] != 2 or (op == "W" and b["local_strb"] != 15):
                        raise ValueError(f"sample {n}: invalid CPU request")
                    local = req
                else:
                    if lower or not local:
                        raise ValueError(f"sample {n}: unowned downstream request")
                    lower = req
            if b[prefix+"rsp_valid"] and b[prefix+"rsp_ready"]:
                if b[prefix+"rsp_error"]:
                    raise ValueError(f"sample {n}: unexpected CPU bus error")
                data = b[prefix+"rsp_data"]
                if prefix == "lower_":
                    if not lower:
                        raise ValueError(f"sample {n}: unsolicited downstream response")
                    beats.append((lower, data))
                    lower = None
                else:
                    if lower or not local:
                        raise ValueError(f"sample {n}: incomplete access")
                    yield n, local, data, beats
                    local, beats = None, []
    if local or lower or beats:
        raise ValueError("unfinished CPU access")


def cache(body, mode, rom):
    """Predict fills, dirty writebacks and MMIO pass-through from upstream words."""
    counters, tags = Counter(), {}
    dirty = None
    observations = {}
    for n, req, data, beats in transfers(body):
        op, addr, value = req
        requests = [r for r, _ in beats]
        base = addr & ~15
        offset = (addr-BASE) % 2048
        shared = BASE <= addr < BASE+SIZE and (64 <= offset < 400 or 512 <= offset < 1216
                                               or 1280 <= offset < 1456)
        if op == "F" and data != unpack_from("<I", rom, addr-fw.BASE)[0]:
            raise ValueError(f"sample {n}: wrong instruction")
        if shared and mode != "buffers":
            slot = (addr >> 4 ^ addr >> 6) & 1
            hit = tags.get(slot) == base
            expected_reads = [] if hit else [("R", base+i, 0) for i in range(0, 16, 4)]
            if requests != expected_reads or (not hit and op == "R" and data != beats[(addr-base)//4][1]):
                raise ValueError(f"sample {n}: wrong fill for {addr:#x}")
            tags[slot] = base
            counters["hits" if hit else "fills"] += 1
            if op == "W":
                if not hit or dirty is not None:
                    raise ValueError(f"sample {n}: missing input prime")
                dirty = addr
        else:
            want = [req]
            if req == ("W", fw.CONTROL, 1) and dirty is not None and mode != "stale-dma":
                want = [("W", dirty+i, word(layout.initial(), dirty+i)) for i in range(0, 16, 4)] + want
                dirty = None
                counters["clean_words"] += 4
            if requests != want or (op != "W" and data != beats[-1][1]):
                raise ValueError(f"sample {n}: missing bypass or wrong clean sequence at {addr:#x}")
            if req == ("W", fw.CONTROL, 2) and mode != "stale-cpu":
                tags.clear()
                dirty = None
            if fw.CONTROL <= addr < fw.CONTROL+16:
                counters["control"] += 1
            if fw.UART <= addr < fw.UART+16:
                counters["uart"] += 1
        if shared:
            job = (addr-BASE)//2048
            observations.setdefault(job, []).append((n, op, offset, value if op == "W" else data, len(beats)))
    return dict(counters), observations


def physical(body, mode, profile, final):
    retry = profile.endswith("_retry")
    bus = Bus(initial(), retry, size=SIZE)
    commands = Commands(retry)
    for n, (_, after, before) in enumerate(body, 1):
        if mode != "stale-dma":
            commands.step(n, before, after)
        if n == 1:
            bus.view(n, _shared(after), "after")
        else:
            bus.step(n, _shared(before), _shared(after))
    bus.drain(len(body))
    if bytes(bus.memory) != final:
        raise ValueError("physical byte replay disagrees with scan")
    cpu = [a for a in bus.accesses if a.owner == "cpu"]
    dma = [a for a in bus.accesses if a.owner == "dma"]
    if mode == "stale-dma":
        # This counterexample has different arithmetic. Predict each read and
        # write using the independently recomputed first job, not nominal sums.
        if len(dma) != 301:
            raise ValueError("missing malformed job accesses")
        cursor = 0
        for offset, size in ((64, 189), (256, 135), (512, 700), (1280, 175)):
            for i in range(0, size, 4):
                write = offset >= 512
                addr = BASE+offset+i
                count = min(size-i, 4) if write else 4
                data = word(final, addr) & ((1 << (8*count))-1)
                verify(dma[cursor], write, addr, data, (1 << count)-1 if write else 0,
                       last=i % 16 == 12 or i+4 >= size)
                cursor += 1
        log = [dict(job=0, base=BASE, error=0)]
        for key in ("start", "ack"):
            only, = [n for n, (_, _, b) in enumerate(body, 1) if b and b[key]]
            log[0][key] = only
    else:
        log = commands.finish() if mode not in FAULTS else commands.log
        dma_traffic(dma, log)
    if [j["job"] for j in log] != ([0] if mode in FAULTS else ([0] if retry else [])+[0, 1]):
        raise ValueError("unexpected task count")
    for job in log:
        for a in cpu:
            if (job["start"] <= a.sample <= job["ack"] and
                    job["base"] <= a.address < job["base"]+fw.WORK):
                raise ValueError(f"sample {a.sample}: CPU touched DMA-owned buffer")
    return log, bus.collisions, cpu, dma


def audit(rows, mode, profile):
    body, tail = rows[:-SIZE//4], rows[-SIZE//4:]
    rom = program(profile)
    final = scan(tail, mode, rom)
    log, collisions, cpu, dma = physical(body, mode, profile, final)
    stats, reads = cache(body, mode, rom)
    count = 1 if mode in FAULTS else 2
    if set(reads) != set(range(count)):
        raise ValueError("missing CPU buffer access")
    evidence = []
    for job in range(count):
        addr = BASE+job*2048
        start = next(j["start"] for j in log if j["job"] == job)
        ack = max(j["ack"] for j in log if j["job"] == job)
        accesses = reads[job]
        offsets = (512,) if mode in FAULTS else (512, 1208, 1280, 1452)
        want = [("R", 64, word(initial(), addr+64)), ("W", 64, word(layout.initial(), addr+64)),
                ("R", 512, word(initial(), addr+512))]
        want.extend(("R", off, word(initial() if mode == "stale-cpu" else final, addr+off)) for off in offsets)
        if ([a[1:4] for a in accesses] != want or not accesses[2][0] < start < ack < accesses[3][0]):
            raise ValueError(f"job {job}: unexpected CPU buffer transaction or time")
        d = next(a for a in dma if a.address == addr+64)
        writes = [a.sample for a in cpu if a.write and addr+64 <= a.address < addr+80]
        if len(writes) != {"buffers": 1, "stale-dma": 0}.get(mode, 4) or any(n >= start for n in writes):
            raise ValueError(f"job {job}: dirty line not handed off before start")
        at, _, _, data, traffic = accesses[3]
        evidence.append(dict(job=job, input_stores=writes, start=start, dma_first=d.sample, dma_word=d.word,
                             ack=ack, cpu_first=at, cpu_word=data, lower_reads=traffic))
    wire = decode(body)
    if wire != ([] if mode in FAULTS else [49, 50]):
        raise ValueError("unexpected UART result")
    for prefix, key in (("cfg_", "control"), ("uart_", "uart")):
        check = protocol.check(_channels(body, prefix), single=True)["handshakes"]
        if check["aw"]+check["ar"] != stats[key] or not stats[key]:
            raise ValueError(f"missing {prefix} MMIO")
    first = None
    if mode in FAULTS:
        sample = evidence[0]
        owner = "dma" if mode == "stale-dma" else "cpu"
        addr = BASE+(64 if owner == "dma" else 512)
        want = word(layout.expected(), addr)
        actual = sample[owner+"_word"]
        if want == actual:
            raise ValueError("counterexample did not expose stale data")
        first = dict(sample=sample[owner+"_first"], owner=owner, address=addr, expected=want, actual=actual)
    return dict(samples=len(body), scan=len(tail), uart=wire, exit=word(final, BASE), cache=stats,
                contested=collisions, handoffs=evidence, dma_grants=len(dma), first_stale=first,
                memory_sha256=sha256(final).hexdigest(), rom_sha256=sha256(rom).hexdigest())
