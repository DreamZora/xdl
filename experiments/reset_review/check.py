"""Independent DMA schedule, byte ownership, and serial line expectations."""
from collections import deque
from hashlib import sha256

from ..r8 import firmware as fw
from ..r8.system import words, write_history

OLD = bytes.fromhex("96 01 5a e3")
COMMAND = 0x200c


def equal(label, got, expected):
    if got != expected:
        raise ValueError(f"{label}: expected {expected}, got {got}")


def marker(case):
    return 0xad if case.external else 0x4b


def control(case, pre, post):
    """Require the intended program, including which reset path it took."""
    writes, causes, polls, boots = [], [], [], []
    for n, (p, q) in enumerate(zip(pre, post)):
        equal(f"edge {n} reset", (p["wd_reset"], p["cause"]),
              (int(not case.external and n == case.cut), int(not case.external and n >= case.cut)))
        equal(f"edge {n} error", p["fault"] | p["trap"] | p["cpu_fault"] | p["error"], 0)
        if p["retire"] and p["pc"] == fw.BASE:
            boots.append(n)
        equal(f"edge {n} paired write", p["cfg_awvalid"], p["cfg_wvalid"])
        if p["cfg_awvalid"]:
            equal(f"edge {n} write", (p["cfg_awready"], p["cfg_wready"], p["cfg_wstrb"],
                  q["cfg_bvalid"], q["cfg_bresp"]), (1, 1, 15, 1, 0))
            writes.append((n, p["cfg_awaddr"], p["cfg_wdata"]))
        if p["cfg_arvalid"]:
            equal(f"edge {n} read", (p["cfg_arready"], q["cfg_rvalid"], q["cfg_rresp"]), (1, 1, 0))
            addr = p["cfg_araddr"]
            if addr == fw.WATCHDOG:
                causes.append(q["cfg_rdata"])
            if addr == fw.UART:
                equal(f"edge {n} space read", q["cfg_rdata"], p["space"])
                polls.append(q["cfg_rdata"])
    equal("reset vectors", [n > case.cut for n in boots], [False, True])
    equal("watchdog cause reads", causes, [0, int(not case.external)])
    equal("space polling", polls, [0]*(len(polls)-1)+[1])
    if case.resume > case.cut and len(polls) < 2:
        raise ValueError("no blocked poll while serial clock stopped")
    expected = [(fw.UART, x) for x in OLD] + [
        (0x2000, fw.SRC), (0x2004, fw.DST), (0x2008, 253), (fw.WATCHDOG, 165),
        (COMMAND, 1), (fw.UART, marker(case)), (0x2000, fw.DATA+0xc0),
        (0x2004, fw.DATA+0x340), (0x2008, 5), (COMMAND, 1), (COMMAND, 2), (fw.RESULT, 1)]
    equal("MMIO program", [(a, d) for _, a, d in writes], expected)
    arm = writes[7][0]
    equal("watchdog arm", arm, 108 if case.mode == "off" else 176)
    if not case.external:
        equal("restart edge", case.cut, arm+65)
    equal("result held", [n for n, p in enumerate(post) if p["done"]],
          list(range(writes[-1][0], len(post))))
    return writes, dict(boots=boots, blocked_polls=len(polls)-1, arm=arm, result=writes[-1][0])


def dma(case, pre, post, scans, writes):
    first, second = [n+2 for n, a, w in writes if (a, w) == (COMMAND, 1)]
    equal("first AR", first, 123 if case.mode == "off" else 206)
    ack = writes[-2][0]+1
    image = fw.data()
    schedule = {k: [] for k in "ar r w b".split()}
    grants = {}

    def burst(ar, beats, source, dest, tail):
        schedule["ar"].append(ar)
        for beat in range(beats):
            schedule["r"].append(ar+2+2*beat)
            w = ar+2*beats+1+2*beat
            schedule["w"].append(w)
            offset = source+4*beat
            data = int.from_bytes(image[offset:offset+4], "little")
            grants[w+1] = (fw.DATA+dest+4*beat, data, tail if beat == beats-1 else 15)
        schedule["b"].append(ar+4*beats+1)

    for block in range(3):
        burst(first+18*block, 4, 0x40+block*16, 0x200+block*16, 15)
    for channel, cycles in schedule.items():
        schedule[channel] = [n for n in cycles if n <= case.cut]
    grants = {n: value for n, value in grants.items() if n <= case.cut}
    count = 4*sum(n < case.cut for n in grants)
    equal("retained prefix", count, 36 if case.external else 40 if case.mode == "off" else 32)
    burst(second, 2, 0xc0, 0x340, 1)
    last_b = second+9
    if not case.cut < second < last_b < ack < writes[-1][0]:
        raise ValueError("incorrect new transfer or acknowledgement order")
    for channel, cycles in schedule.items():
        seen = [n for n, p in enumerate(pre) if p[f"d_{channel}valid"] and p[f"d_{channel}ready"]]
        equal(f"DMA {channel} candidates", seen, cycles)
    for n, p in enumerate(pre):
        equal(f"edge {n} DMA control",
              (p["start"], p["busy"], p["irq"], p["ack"], p["d_bresp"]),
              (int(n in (first-1, second-1)), int(first <= n <= case.cut or second <= n <= last_b),
               int(last_b < n <= ack), int(n == ack), 0))
        equal(f"edge {n} write grant", p["wr_fire"], int(n in grants))
        if n in grants:
            equal(f"edge {n} payload", (p["grant_dma"], p["grant_addr"], p["wr_data"], p["wr_strb"]),
                  (1, *grants[n]))
    equal("restart cleared transfer", [post[case.cut][k] for k in ("irq", "busy", "d_bvalid", "d_rvalid")],
          [0]*4)

    # Compare the scan against an independent prefix copy, then the original
    # R8 write history. Never use wr_fire to derive the expected prefix.
    want = bytearray(image)
    want[0x200:0x200+count] = image[0x40:0x40+count]
    for label, ram in zip(("before", "after", "final"), scans, strict=True):
        if label == "final":
            want[0x340:0x345] = image[0xc0:0xc5]
        if ram != want:
            offset = next(i for i in range(0, len(want), 4) if ram[i:i+4] != want[i:i+4])
            equal(f"{label} RAM {fw.DATA+offset:#x}", ram[offset:offset+4].hex(), want[offset:offset+4].hex())
    excluded = {0, 1}
    if case.external:
        excluded.update(range(case.cut, case.cut+3))
    shadow, enables = write_history(pre, reset_edges=excluded)
    equal("reconstructed byte counts", enables, [0, count+5])
    equal("write history", shadow, want)
    raw = sum(p["wr_strb"].bit_count() for p in pre if p["wr_fire"])
    return dict(cut=case.cut, cancelled="B" if case.cut in schedule["b"] else "write",
                prefix_bytes=count, raw_grant_bytes=raw,
                write_candidates=[n for n in grants if n <= case.cut],
                accepted_w=[n for n in schedule["w"] if n < case.cut],
                completed_b=[n for n in schedule["b"] if n < case.cut],
                actual_bytes=enables[1], new_b=last_b, ack=ack,
                ram_sha256=[sha256(r).hexdigest() for r in scans])


def serial(stimulus, rows, pre, post, writes):
    """Use delayed credits and a byte queue. No Gray pointer or RTL state arithmetic."""
    case = stimulus.case
    offers = {n: word for n, addr, word in writes if addr == fw.UART}
    pending, released, fifo = deque(), deque(), deque()
    sent, launches, wire = [], [], []
    incoming, io, line, active = 0, 0, 1, 0
    ready_at = len(pre)
    full_at = None
    for n, (p, q) in enumerate(zip(pre, post)):
        tick = stimulus.events[stimulus.post[n]]["io_clk"] and not stimulus.events[stimulus.pre[n]]["io_clk"]
        while released and released[0] <= n:
            released.popleft()
            incoming -= 1
        equal(f"edge {n} tx_ready", p["space"], int(n >= ready_at and incoming < 4))
        equal(f"edge {n} push", p["push"], int(n in offers))
        valid = bool(pending and pending[0][0] <= io)
        launch = active == 0 and bool(fifo)
        ready = len(fifo) < 2 or launch
        equal(f"edge {n} receiver", (p["valid"], p["payload_io"], p["take"]),
              (int(valid), pending[0][1] if valid else 0, int(ready)))
        equal(f"edge {n} pre UART", p["uart_tx"], line)
        if n == case.cut:
            in_frame = case.resume < n
            equal("ownership before restart", (len(pending), len(fifo), line, bool(active)),
                  (1, 2, 0, True) if in_frame else (4, 0, 1, False))
        if n == case.cut and case.external:
            if case.early:
                equal("asynchronous assertion with clocks stopped",
                      rows[stimulus.post[n]-1]["uart_tx"], 1)
            pending.clear()
            released.clear()
            fifo.clear()
            wire.clear()
            incoming, io, line, active = 0, 0, 1, 0
            ready_at = len(pre)
        elif tick:
            io += 1
            if io == 2:
                ready_at = n+3
            if launch:
                byte = fifo.popleft()
                wire.append(byte)
                launches.append(n)
                active = 250
                frame = [0] + [(byte >> b) & 1 for b in range(8)] + [1]
            if valid and ready:
                fifo.append(pending.popleft()[1])
                released.append(n+3)
                sent.append(n)
            if active:
                line = frame[(250-active)//25]
                active -= 1
            else:
                line = 1
        if n in offers:
            equal(f"edge {n} accepted", (p["space"], p["payload"]), (1, offers[n]))
            pending.append((io+2, offers[n]))
            incoming += 1
        if incoming == 4 and full_at is None:
            full_at = n+1
        equal(f"edge {n} UART", q["uart_tx"], line)
    expected = (b"" if case.external else OLD) + bytes([marker(case)])
    equal("wire bytes in final epoch", bytes(wire), expected)
    equal("fully drained", (len(pending), len(fifo), active, incoming), (0, 0, 0, 0))
    if full_at is None or full_at >= case.resume or launches[-1]+550 > len(pre):
        raise ValueError("missing full stop or idle tail")
    return dict(pushes=list(offers), full=full_at, delivered=sent, launches=launches,
                bytes_hex=bytes(wire).hex(), cancelled_hex=OLD.hex() if case.external else "")


def inspect(stimulus, rows):
    pre = [rows[i] for i in stimulus.pre]
    post = [rows[i] for i in stimulus.post]
    scans = []
    for i in stimulus.scans:
        scan = rows[i:i+256]
        for address, row in enumerate(scan):
            equal(f"event {i+address} stopped line", row["uart_tx"], rows[i-1]["uart_tx"])
        scans.append(words([r["probe_ram"] for r in scan]))
    writes, program = control(stimulus.case, pre, post)
    memory = dma(stimulus.case, pre, post, scans, writes)
    uart = serial(stimulus, rows, pre, post, writes)
    return dict(program=program, dma=memory, uart=uart)


def negative(stimulus, rows, fault):
    expected = dict(store="after RAM 0x80004228", serial="edge 307 UART")[fault]
    try:
        inspect(stimulus, rows)
    except ValueError as error:
        if not str(error).startswith(expected+":"):
            raise
        return str(error)
    raise ValueError(f"missed {fault} mutation")
