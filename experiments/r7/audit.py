"""Trace-level checks independent of the cache coroutine and the board model."""
from collections import Counter
from hashlib import sha256
from struct import pack_into, unpack_from

from ..mcu.audit import _equal
from ..r6c import arbiter, board, cpu, firmware as fw
from ..r6c.arbiter import effects
from ..r6c.cpu.transfers import _control, _done
from ..r6c.protocol import task
from . import generate


def _physical(body, mode, profile, final):
    """Recover word grants from tickets and byte effects from accepted writes."""
    retry = int(profile == "retry")
    bus = arbiter.Bus(generate.data(), retry)
    for n, (pins, post, pre) in enumerate(body, 1):
        _equal(f"sample {n} fixture", pins, dict(rst=int(n == 1), inject=retry, scan=0, scan_addr=0))
        if n == 1:
            bus.view(n, arbiter._shared(post), "after")
        else:
            bus.step(n, arbiter._shared(pre), arbiter._shared(post))
    bus.drain(len(body))
    dma = [a for a in bus.accesses if a.owner == "dma"]
    source = generate.data() if mode == "stale-dma" else fw.data()
    commands = effects.dma_traffic(dma, retry, source)
    effects.control(body, commands)
    src, dst = fw.SRC-fw.DATA, fw.DST-fw.DATA
    expected = bytearray(source)
    expected[dst:dst+fw.LENGTH] = source[src:src+fw.LENGTH]
    scratch = 0
    stores = []
    for a in bus.accesses:
        if a.owner != "cpu":
            continue
        if fw.SRC <= a.address < fw.SRC+256 or fw.DST <= a.address < fw.DST+256:
            if commands[0]["start"] <= a.sample <= commands[-1]["ack"]:
                raise ValueError(f"sample {a.sample}: CPU touched a DMA-owned line")
        if a.write and a.address == fw.SCRATCH:
            scratch += 1
            effects.verify(a, True, fw.SCRATCH, scratch, 15)
        elif a.write:
            stores.append((a.address, a.word, a.mask))
    _equal("scratch activity", bool(scratch), profile == "race")
    pack_into("<I", expected, fw.SCRATCH-fw.DATA, scratch)
    writes = []
    if mode != "stale-dma":
        count = 4 if mode in ("handoff", "stale-cpu") else 1
        for i in range(count):
            addr = fw.SRC+4*i
            writes.append((addr, effects.word(source, addr), 15))
    if mode not in generate.NEGATIVE:
        writes.extend([(fw.IRQ_COUNT, 1+retry, 15), (fw.ERROR_COUNT, retry, 15)])
    writes.append((fw.EXIT, 4 if mode in generate.NEGATIVE else 1, 15))
    _equal("CPU RAM writes", stores, writes)
    for addr, value, _ in writes:
        pack_into("<I", expected, addr-fw.DATA, value)
    effects.compare(bus.memory, expected, "physical replay")
    effects.compare(final, expected, "scan")
    stats = task.check(board._dma_rows(body))
    _equal("DMA task", (stats["write_errors"], stats["done"], stats["acks"]), (retry, 1, 1+retry))
    return dict(dma_first=dma[0].word, scratch=scratch, collisions=bus.collisions,
                dma_bytes=fw.LENGTH, commands=commands, ram_sha256=sha256(final).hexdigest())


def _projection(body, mode, rom):
    """Between two CPU boundaries, check the downstream words for each request."""
    done = _done(body, "m0")
    ctrl = _control(body, done)
    ram = {n: t for n, t in done.items() if fw.DATA <= t[1] < fw.DATA+fw.SIZE}
    _equal("shared RAM responses", _done(body, "c"), ram)
    useful, tags = {}, {}
    requests, pending = [], []
    seen, invalidated = set(), set()
    lru = dict(i=[], d=[])
    counters = Counter()
    active = lower = None
    prefix = "local_" if mode == "off" else "lower_"
    for n, (_, _, pre) in enumerate(body[1:], 2):
        label = f"sample {n}"
        if pre["local_req_valid"]:
            _equal(label + " outstanding", active, None)
            _equal(label + " width", (pre["local_req_ready"], pre["local_size_code"],
                                      pre["local_strb"], pre["local_addr"] % 4), (1, 2, 15, 0))
            op = "F" if pre["local_fetch"] else "W" if pre["local_write_en"] else "R"
            addr = pre["local_addr"]
            discard = False
            if pre["retire"]:
                _equal(label + " prefetch", (op, addr), ("F", pre["pc"]+4))
                discard = pre["next_pc"] != addr or body[n][2]["interrupt"]
            active = op, addr, pre["local_req_data"], discard
        _equal(label + " lower ready", pre[prefix+"req_ready"], int(lower is None))
        _equal(label + " lower response", (pre[prefix+"rsp_valid"], pre[prefix+"rsp_error"],
                                          pre[prefix+"rsp_ready"]),
               (int(n in done), 0, int(lower is not None)))
        if pre[prefix+"req_valid"]:
            if lower or not active:
                raise ValueError(f"{label}: unexpected downstream request")
            kind = "F" if pre[prefix+"fetch"] else "W" if pre[prefix+"write_en"] else "R"
            lower = kind, pre[prefix+"addr"], pre[prefix+"req_data"]
        if n in done:
            if not lower:
                raise ValueError(f"{label}: unexpected downstream response")
            kind, at, payload = lower
            data = payload if kind == "W" else pre[prefix+"rsp_data"]
            _equal(label + " lower transfer", done[n], (kind, at, 15 if kind == "W" else 0, data, 0))
            lower = None
            pending.append(done[n])
        if not pre["local_rsp_valid"]:
            continue
        if active is None:
            raise ValueError(f"{label}: orphan response")
        op, addr, value, discard = active
        _equal(label + " response", (pre["local_rsp_ready"], pre["local_rsp_error"]), (1, 0))
        data = value if op == "W" else pre["local_rsp_data"]
        transfer = (op, addr, 15 if op == "W" else 0, data, 0)
        counters["local"] += 1
        if op == "F":
            if not fw.BASE <= addr < fw.BASE+len(rom):
                raise ValueError(f"{label}: fetch outside ROM")
            _equal(label + " instruction", data, unpack_from("<I", rom, addr-fw.BASE)[0])
        # Separate I and D tag history. Predict the external transfers without
        # consulting the internal line-valid, hit or writeback signals.
        line = addr & ~15
        which = "i" if op == "F" else "d"
        slot = which, bool(addr & 16) ^ bool(addr & 64)
        shared = fw.SRC <= addr < fw.SRC+256 or fw.DST <= addr < fw.DST+256
        cached = (mode != "off" if op == "F" else
                  mode not in ("off", "i") and fw.DATA <= addr < fw.IRQ_COUNT
                  and not (mode == "buffers" and shared))
        if cached:
            if tags.get(slot) == line:
                counters[which+"_hit"] += 1
                _equal(label + " hit traffic", pending, [])
            else:
                if line not in seen:
                    reason = "cold"
                elif line in invalidated:
                    reason = "invalidated"
                else:
                    reason = "conflict" if line in lru[which] else "capacity"
                counters[which+"_"+reason] += 1
                if slot in tags:
                    counters[which+"_replace"] += 1
                expected = [("F" if op == "F" else "R", line+4*i, 0) for i in range(4)]
                _equal(label + " fill", [t[:3] for t in pending], expected)
                tags[slot] = line
                if op != "W":
                    _equal(label + " fill response", data, pending[(addr-line)//4][3])
            seen.add(line)
            invalidated.discard(line)
            # Same-size fully associative LRU shadow for 3C miss accounting.
            lru[which] = ([line] + [v for v in lru[which] if v != line])[:2]
        else:
            counters[which+"_pass"] += 1
            # Only the prelude dirties a line. START must wait for its last B.
            if (op, addr, data) == ("W", 0x200c, 1) and mode in ("handoff", "stale-cpu") and not counters["wb"]:
                wanted = [("W", fw.SRC+4*i, 15, effects.word(fw.data(), fw.SRC+4*i), 0) for i in range(4)]
                _equal(label + " flush", pending[:-1], wanted)
                counters["wb"] += 1
                pending = pending[-1:]
            if (op, addr, data) == ("W", 0x200c, 2) and mode != "stale-cpu":
                invalidated.update(v for k, v in tags.items() if k[0] == "d")
                lru["d"].clear()
                tags = {k: v for k, v in tags.items() if k[0] == "i"}
            _equal(label + " bypass", pending, [transfer])
        for kind, at, _, word, code in pending:
            _equal(label + " AXI status", code, 0)
            if kind == "F":
                _equal(label + " ROM", word, unpack_from("<I", rom, at-fw.BASE)[0])
        if discard:
            counters["discarded"] += 1
        else:
            useful[n] = transfer
        if addr == fw.DST and op == "R":
            requests.append(data)
        active, pending = None, []
    _equal("outstanding CPU transfer", (active, lower, pending), (None, None, []))
    first = {"stale-dma": generate.OLD_SOURCE, "stale-cpu": fw.GUARD}.get(mode, generate.NEW_SOURCE)
    _equal("CPU destination loads", requests, [fw.GUARD, first])
    return useful, dict(counters, cpu_first=first, ctrl=ctrl, lower=len(done))


def audit(case, mode, rows):
    body, scan = rows[:case.samples], rows[case.samples:]
    _equal("scan count", len(scan), 256)
    rom = generate.image(case.profile)
    final = bytearray()
    for i, (pins, post, pre) in enumerate(scan):
        _equal("scan", pins, dict(rst=1, inject=int(case.profile == "retry"), scan=1, scan_addr=i))
        for view in (pre, post):
            _equal(f"ROM scan {i}", view["probe_rom"], unpack_from("<I", rom, i*4)[0])
            for k in ("wr_fire", "rd_fire", "grant", "irq", "retire", "m0_awvalid", "m0_arvalid"):
                _equal(f"scan {i} {k}", view[k], 0)
        _equal("RAM scan", pre["probe_ram"], post["probe_ram"])
        final.extend(post["probe_ram"].to_bytes(4, "little"))
    memory = _physical(body, mode, case.profile, bytes(final))
    useful, activity = _projection(body, mode, rom)
    if mode in generate.NEGATIVE:
        last = body[-1][2]
        _equal("failure signature", (last["retire"], last["pc"], last["mem_addr"],
                                     last["wmask"], last["mem_data"]), (1, fw.FINISH, fw.EXIT, 15, 4))
        program = dict(exit=4)
    else:
        events, program = cpu._retired(body, useful, rom)
        _equal("prelude", events[:2], [("W", fw.SRC, generate.NEW_SOURCE), ("R", fw.DST, fw.GUARD)])
        program.update(cpu.workload.check(events[2:], case.profile))
        _equal("scratch match", program["scratch"], memory["scratch"])
    return dict(samples=case.samples, memory=memory, cache=activity, program=program)
