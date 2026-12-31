"""Pin-level verdict from the frozen map, never from generated Xumi or the software header."""

from collections import Counter

from experiments.stage78lang import require
from experiments.stage151.fabric import oracle as pair
from experiments.stage151.fabric.__main__ import audit as audit_pair

# The fixture owns the addresses and the positive lists for both initiators.
BASES = (0x1000, 0x4000, 0x8000)
READ_CLEAR = 0x800C


def ports(count, monitor):
    inputs, outputs = pair.INPUTS.copy(), pair.OUTPUTS.copy()
    if count == 3:
        inputs.update(pair.named("s2_", pair.BANK_IN))
        outputs.update(pair.named("s2_", pair.BANK_OUT))
    if not monitor:
        for m in range(2):
            del outputs[f"m{m}_violation"]
    return inputs, outputs


def traffic(count, legacy):
    extra = dict(s2_ready=1, s2_version=51, s2_errors=0, s2_pending=0) if count == 3 else {}
    for old, _, _ in legacy:
        yield old | extra

    # Fixed windows of eight cycles: last possible dispatch at +2, stalled target
    # accepted at +4, response accepted at +6. No timing depends on observed pins.
    idle = dict.fromkeys(pair.INPUTS, 0) | extra
    idle.update(s0_ready=1, s1_ready=1, s0_version=49, s1_version=50)
    yield idle | {"rst": 1}

    def burst(*, read=None, write=None, prot=0, inject=0):
        for t in range(8):
            beat = idle.copy()
            for m in range(2):
                key = f"m{m}_"
                beat[key + "rready"] = beat[key + "bready"] = int(t >= 6)
                if read and t == 0:
                    beat.update(pair.named(key, dict(arvalid=1, araddr=read[m], arprot=prot)))
                if write:
                    address, data, strobe = write[m]
                    # Either master can present W first, AW first or both together.
                    if t == int((prot + m) % 3 == 1):
                        beat.update(pair.named(key, dict(awvalid=1, awaddr=address, awprot=prot)))
                    if t == int((prot + m) % 3 == 2):
                        beat.update(pair.named(key, dict(wvalid=1, wdata=data, wstrb=strobe)))
            if count == 3:
                beat.update(s2_ready=int(t >= 4))
                if read == (0x4004, READ_CLEAR):
                    beat.update(s1_ready=int(t >= 4))  # simultaneous s1/s2 execution
                if t == 0:
                    beat.update(s2_errors=inject, s2_pending=0xA55 if inject else 0)
            yield beat

    # First attempt is a denied read while the flag is set. Hold the response
    # so that an accidental read-clear is visible even if RDATA was suppressed.
    yield from burst(read=(READ_CLEAR, 0x1004), inject=0xA5)
    yield from burst(read=(0x4004, READ_CLEAR))
    yield from burst(read=(0x4004, READ_CLEAR))
    for prot in range(8):
        yield from burst(write=((0x8000, 0xBAD, 15), (0x4000, 0x432, 15)), prot=prot)
        yield from burst(read=(0x8000, 0x8000), prot=prot)
        yield from burst(write=((0x1000, 0xEDD, 3), (0x8000, 0x250 + prot, 1 + prot % 3)),
                         prot=prot)
        yield from burst(read=(0x1000, 0x8000), prot=prot)
        yield from burst(write=((0x8008, 0xFFF, 15), (0x8008, 1 << prot, 1)),
                         prot=prot, inject=0x12)
        yield from burst(read=(0x800C, 0x8008), prot=prot)
        yield from burst(read=(0x8004, READ_CLEAR), prot=prot)
    for address in (0x7FFF, 0x8004, 0x800F, 0x801F, 0x8020, 0x80008000):
        yield from burst(read=(address, address))
        yield from burst(write=((address, 1, 15), (address, 2, 15)))


def suite(count, monitor=True):
    """Sample the old state, retire actual target effects and advance ingress queues."""
    require(count in (2, 3), count)
    legacy, stats = pair.suite(BASES[:2], 0)
    require(len(legacy) == 830 and stats["contended"], stats)
    allowed = (BASES[:2], BASES[:count])
    rows = []
    for t, p in enumerate(traffic(count, legacy)):
        def observe():
            observed = {}
            jobs = [c.active for c in clients]
            for i, c in enumerate(clients):
                s = c.sample()
                if not monitor:
                    del s["violation"]
                observed.update(pair.named(f"m{i}_", s))
            for i, bank in enumerate(banks):
                prefix = f"s{i}_"
                observed.update(pair.named(prefix, bank.sample(jobs, pair.pins(p, prefix))))
            return observed

        before = observe() if t else None
        if p["rst"]:
            clients = [pair.Endpoint(), pair.Endpoint()]
            banks = [pair.Window(b, 0) for b in BASES[:count]]
        else:
            replies = [None, None]
            for i, bank in enumerate(banks):
                prefix = f"s{i}_"
                target = pair.pins(before, prefix)
                response = bank.advance(target, pair.pins(p, prefix))
                if response:
                    owner = target["owner"]
                    require(replies[owner] is None, ("multiple completions", t + 1, owner))
                    replies[owner] = response
            for m, client in enumerate(clients):
                client.advance(pair.pins(p, f"m{m}_"), replies[m], allowed[m])
        rows.append((p, observe(), before))
    require(all(not c.channels and c.active is None for c in clients), "undrained endpoint")
    # Even the third-window build must match the original timing and all original pins.
    for t, (row, old) in enumerate(zip(rows[:len(legacy)], legacy, strict=True), 1):
        for actual, expected in zip(row, old, strict=True):
            if expected is not None:
                require(all(actual[k] == v for k, v in expected.items()
                            if monitor or not k.endswith("_violation")), ("old trace", t))
    return rows


def audit(rows, count):
    """Count on pins, never infer completion from the final register contents."""
    counts = audit_pair(rows)
    if count == 2:
        return counts
    peers = {key: counts.pop(key) for key in ("dual_commit", "read", "wait", "write",
             "read_clear", "set_on_read_clear", "while_peer_stalled")}
    extras = Counter()
    denied = {}
    clear = []
    for t, (p, a, b) in enumerate(rows, 1):
        if p["rst"]:
            denied.clear()
            continue
        if b["s2_req"]:
            require(b["s2_owner"] == 1 and 0x8000 <= b["s2_addr"] < 0x8020, (t, b))
            extras["s2_wait"] += not b["s2_ack"]
        if b["s2_ack"]:
            require(b["s2_req"], (t, b))
            extras["s2_error" if b["s2_err"] else "s2_write" if b["s2_wr"] else "s2_read"] += 1
            extras["s2_parallel"] += b["s0_ack"] or b["s1_ack"]
            if b["s2_addr"] == READ_CLEAR and not b["s2_wr"]:
                clear.append(b["s2_rdata"])
        for req, ch in (("ar", "r"), ("aw", "b")):
            if p[f"m0_{req}valid"] and b[f"m0_{req}ready"]:
                denied[ch] = 0x8000 <= p[f"m0_{req}addr"] < 0x8020
            if b[f"m0_{ch}valid"] and p[f"m0_{ch}ready"] and denied.pop(ch):
                require(b[f"m0_{ch}resp"] == 3 and (ch == "b" or b["m0_rdata"] == 0), (t, b))
                extras[f"m0_{ch}_denied"] += 1
        if t == 838:  # Accepted denied read, after four cycles of response backpressure.
            require(b["m0_rvalid"] and b["m0_rresp"] == 3 and p["m0_rready"]
                    and a["s2_q_errors"] == 0xA5, (t, b, a))
    require(clear[:2] == [0xA5, 0] and all(extras[k] for k in
            ("s2_wait", "s2_parallel", "s2_error", "s2_read", "s2_write", "m0_r_denied", "m0_b_denied")),
            (clear, extras))
    return counts | extras | dict(s0_s1=peers, s2_read_clear=len(clear), s2_first_clear_pair=clear[:2])
