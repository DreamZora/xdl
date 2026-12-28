"""Clock-level reference. No XDL implementation or compiler required."""
from collections import Counter
from hashlib import sha256
import json
from random import Random

SEED = 820621
FULL = 4095
BASE = ("read_new", "ignore_mask", "alias", "resample", "lose_refill", "stall_writes",
        "erase", "reset_write")
EXTRA = ("ignore_post", "whole_word", "same_value", "zero_mask")


def ports(modified=False):
    inputs = dict(clk=1, rst=1, wr_valid=1, wr_addr=3, wr_data=12, wr_mask=12,
                  rd_valid=1, rd_addr=3, rd_tag=3, rsp_ready=1)
    outputs = dict(wr_ready=1, rd_ready=1, rsp_valid=1, rsp_error=1, rsp_tag=3, rsp_data=12)
    if modified:
        inputs.update(rd_post=1)
        outputs.update(rsp_bypass=1)
    return inputs, outputs


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def stimulus():
    """Source tracks only offered/held handshakes, never the reference data."""
    rng = Random(SEED)
    busy, pending = False, None
    trace = []

    def cycle(read=None, write=None, ready=1, reset=0):
        nonlocal busy, pending
        query = pending if pending is not None and not reset else read
        a, t, p = query or (rng.randrange(8), rng.randrange(8), rng.randrange(2))
        b, d, m = write or (rng.randrange(8), rng.randrange(4096), rng.randrange(4096))
        trace.append(dict(rst=reset, wr_valid=int(write is not None), wr_addr=b, wr_data=d,
                          wr_mask=m, rd_valid=int(query is not None), rd_addr=a, rd_tag=t,
                          rd_post=p, rsp_ready=ready))
        blocked = busy and not ready and not reset
        pending = query if blocked else None
        busy = not reset and (blocked or query is not None)

    cycle(reset=1)
    for addr in range(6):
        cycle(write=(addr, 0xA53 ^ (addr * 0x135), FULL))
    cycle((2, 7, 0), (2, 0x530, 0x0F0))
    cycle((2, 3, 1), (2, 0x82B, 0x505))
    for n in range(19):
        cycle((2, 1, 1), (2, n+1, FULL), ready=0)
    cycle(write=(2, 19, FULL))  # Valid same-value bypass.
    cycle((2, 6, 1), (2, 0, 0))
    cycle((6, 5, 1), (6, 0xFFF, FULL))
    cycle((7, 2, 0), (7, 0, FULL), ready=0)
    cycle()
    cycle((0, 2, 0))
    cycle((3, 6, 1), ready=0)
    cycle((3, 5, 1), (0, 0xFFF, FULL), reset=1)
    cycle((0, 1, 1))
    for bit in range(12):
        cycle((5, bit % 8, bit % 2), (5, (bit * 301) & FULL, 1 << bit))
    for n in range(640):
        addr = rng.randrange(8)
        query = (addr, rng.randrange(8), rng.randrange(2)) if rng.randrange(5) else None
        patch = (addr if n % 3 else rng.randrange(8), rng.randrange(4096),
                 rng.choice((0, FULL, rng.randrange(4096), 1 << (n % 12))))
        cycle(query, patch if rng.randrange(4) else None, rng.randrange(2), int(n in (157, 321, 573)))
    cycle()
    cycle()
    for addr in range(8):
        cycle((addr, 7-addr, addr % 2))
    cycle()
    cycle()
    require(not busy and pending is None, "source did not drain")
    return trace


def merge(old, data, mask):
    # Full initialization is an explicit input contract. Never prefill the RAM.
    require(old is not None or mask == FULL, "partial first write")
    if mask == FULL:
        return data
    return sum(((data if mask & (1 << bit) else old) >> bit & 1) << bit for bit in range(12))


def replay(modified=False, fault=None, force_old=False):
    require(fault is None or fault in BASE + (EXTRA if modified else ()), fault)
    table, slot, held = {}, None, None
    rows, count = [], Counter()
    masks, stall = set(), 0

    def visible(inp):
        if inp["rst"]:
            return dict.fromkeys(ports(modified)[1], 0)
        free = slot is None or bool(inp["rsp_ready"])
        data, err, tag, hit, _ = slot or (0, 0, 0, 0, 0)
        pins = dict(wr_ready=int(free or fault != "stall_writes"), rd_ready=int(free),
                    rsp_valid=int(slot is not None), rsp_error=err, rsp_tag=tag, rsp_data=data)
        if modified:
            pins["rsp_bypass"] = hit
        return pins

    for src in stimulus():
        if not modified:
            del src["rd_post"]
        elif force_old:
            src["rd_post"] = 0
        before = visible(src)
        if src["rst"]:
            count["cancelled"] += int(slot is not None)
            count["blocked_cancelled"] += int(held is not None)
            slot, held, stall = None, None, 0
            if fault == "erase":
                table = dict.fromkeys(range(6), 0)
            if fault == "reset_write" and src["wr_valid"] and src["wr_addr"] < 6:
                table[src["wr_addr"]] = src["wr_data"]
        else:
            a, b = src["rd_addr"], src["wr_addr"]
            request = (src["rd_valid"], a, src["rd_tag"], src.get("rd_post", 0))
            if held is not None and fault is None:
                require(held == request, "changed a blocked query")
            read = src["rd_valid"] and before["rd_ready"]
            take = before["rsp_valid"] and src["rsp_ready"]
            held = request if src["rd_valid"] and not read else None
            write = src["wr_valid"] and before["wr_ready"]
            valid_write = write and b < 6
            old = table.get(a)
            mask = src["wr_mask"]
            count["accepted"] += read
            count["delivered"] += take
            count["refill"] += int(read and take)
            count["writes"] += write
            if slot and not take:
                stall += 1
                count["max_stall"] = max(count["max_stall"], stall)
                count["error_held"] += slot[1]
                count["write_held_addr"] += int(valid_write and b == slot[4])
            else:
                stall = 0
            if valid_write:
                masks.add(mask)
                table[b] = merge(table.get(b), src["wr_data"], FULL if fault == "ignore_mask" else mask)
            if take:
                slot = None
            elif slot and fault == "resample" and slot[4] < 6:
                slot = (table[slot[4]], *slot[1:])
            if read and not (take and fault == "lose_refill"):
                err = int(a >= 6)
                require(err or old is not None, "uninitialized read")
                same = bool(valid_write and a == b)
                post = bool(src.get("rd_post")) and fault != "ignore_post"
                hit = int(same and post and (mask != 0 or fault == "zero_mask"))
                count["invalid"] += err
                count["same"] += int(same)
                count["bypass"] += hit
                count["same_value"] += int(hit and old == table[a])
                value = 0 if err else old
                if err and fault == "alias":
                    value = table[a-6]
                if hit or (same and fault == "read_new"):
                    value = src["wr_data"] if fault == "whole_word" else table[a]
                if hit and old == value and fault == "same_value":
                    hit = 0
                slot = (value, err, src["rd_tag"], hit, a)
        rows.append((src, visible(src), before))
    if fault is None:
        require(slot is None and held is None, "missing final drain")
        require(count["accepted"] == count["delivered"] + count["cancelled"], count)
        require({0, FULL, *(1 << n for n in range(12))} <= masks, "mask coverage")
        for key in ("refill", "error_held", "blocked_cancelled", "cancelled", "same", "invalid"):
            require(count[key] > 0, key)
        require(count["max_stall"] >= 19 and count["write_held_addr"] >= 19, count)
    return rows, dict(count)


def vectors(modified=False):
    return replay(modified)[0]


def first(rows, changed):
    for index, (clean, bad) in enumerate(zip(rows, changed, strict=True), 1):
        require(clean[0] == bad[0], "stimulus changed")
        for i, phase in ((2, "before"), (1, "after")):
            for pin, value in clean[i].items():
                if value != bad[i][pin]:
                    return [index, phase, pin, value, bad[i][pin]]
    raise ValueError("undetected mutation")


def fingerprint(rows):
    return sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def report():
    result = {}
    for modified in (False, True):
        rows, coverage = replay(modified)
        faults = {name: first(rows, replay(modified, name)[0]) for name in BASE + (EXTRA if modified else ())}
        result["modified" if modified else "original"] = dict(cycles=len(rows), coverage=coverage,
            inputs=fingerprint([row[0] for row in rows]), trace=fingerprint(rows), first=faults)
    return result


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
