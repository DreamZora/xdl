"""Match accepted bus requests to results, including requests that outlive ACK."""
from collections import Counter
from hashlib import sha256

from ...conv.reference import fixtures
from . import BASE, FINISH
from .host import TAGS, payloads


def check(rows, boundaries):
    grants = Counter()
    stalls = Counter()
    writes, reads = [], []
    aw = data = previous_b = previous_r = None
    for n, (p, after, before) in enumerate(rows, 1):
        if p["rst"]:
            aw = data = previous_b = previous_r = None
            continue
        bus = p | before
        if previous_r is not None and previous_r != (before["rvalid"], before["rresp"], before["rdata"]):
            raise ValueError(f"sample {n}: read response moved while stalled")
        if previous_b is not None and previous_b != (before["bvalid"], before["bresp"]):
            raise ValueError(f"sample {n}: write response moved while stalled")
        for channel in ("ar", "aw", "w", "r", "b"):
            if bus[channel+"valid"]:
                (grants if bus[channel+"ready"] else stalls)[channel] += 1
        if p["awvalid"] and before["awready"]:
            aw = n, p["awaddr"]-BASE
        if p["wvalid"] and before["wready"]:
            data = n, p["wdata"], p["wstrb"]
        if aw and data:
            if not after["bvalid"]:
                raise ValueError(f"sample {n}: no write response")
            writes.append((n, aw[1], data[1], data[2], after["bresp"],
                           "aw_first" if aw[0] < data[0] else "w_first" if data[0] < aw[0] else "same"))
            aw = data = None
        if p["arvalid"] and before["arready"]:
            if not after["rvalid"]:
                raise ValueError(f"sample {n}: no read response")
            reads.append((n, p["araddr"]-BASE, after["rdata"], after["rresp"]))
        previous_r = (1, before["rresp"], before["rdata"]) if before["rvalid"] and not p["rready"] else None
        previous_b = (1, before["bresp"]) if before["bvalid"] and not p["bready"] else None
    if aw or data or previous_b or previous_r:
        raise ValueError("incomplete transfer")

    launches = [n for n, addr, value, _, err, _ in writes if addr == 0 and value == 1 and not err]
    acks = [n for n, addr, value, _, err, _ in writes if addr == 0 and value == 2 and not err]
    if len(launches) != 3 or len(acks) != 2:
        raise ValueError(f"unexpected commands: {launches} {acks}")
    tasks = {}
    for index, case in enumerate(fixtures()[:2]):
        start = launches[index]
        scan = boundaries[case.name]["scan"]
        prior = acks[index-1] if index else 0
        end = acks[index]
        loaded = [(addr, word, mask) for n, addr, word, mask, err, _ in writes
                  if prior < n < start and not err and addr >= 0x100]
        if loaded != list(payloads(case, (7, 15)[index])):
            raise ValueError(f"{case.name}: missing, extra or stale values")
        if any(not err for n, _, _, _, err, _ in writes if start < n < end):
            raise ValueError(f"{case.name}: accepted write before acknowledgement")
        active = [(i, b) for i, (_, _, b) in enumerate(rows[start:start+FINISH], 1)]
        beats = [n for n, b in active if b["beat_valid"] and b["beat_ready"]]
        blocked = sum(b["beat_valid"] and not b["beat_ready"] for _, b in active)
        stores = [(n, b) for n, b in active if b["store"]]
        if (len(beats), beats[0], blocked, stores[0][0], stores[-1][0]) != (486, 4, 172, 136, 2161):
            raise ValueError(f"{case.name}: feed or store timing changed")
        if sorted(b["store_index"] for _, b in stores) != list(range(175)):
            raise ValueError(f"{case.name}: wrong store ownership")
        for n, b in stores:
            i = b["store_index"]
            if (b["store_sum"], b["store_value"]) != (case.sums[i] & 0xffffffff, case.quantized[i] & 255):
                raise ValueError(f"sample {n+start}: bad result {i}")
        readback = [(addr, value) for n, addr, value, err in reads if scan <= n < end and not err]
        expected = []
        for i in reversed(range(175)):
            expected.extend(((1024+i*4, case.sums[i] & 0xffffffff),
                             (2048+i*4, case.quantized[i] & 255)))
        expected.append(expected[-2])  # An extra sum[0] response survives acknowledgement.
        if readback != expected:
            raise ValueError(f"{case.name}: incomplete or incorrect scan")
        status = [(addr, value) for n, addr, value, err in reads if start+FINISH < n < scan and not err]
        if status != [(4, 2), (8, index+1), (16, TAGS[index])]:
            raise ValueError(f"{case.name}: completion metadata changed")
        tasks[case.name] = dict(launch=start, ack=end, beats=len(beats), stalls=blocked,
                                first_store=stores[0][0]+start, last_store=stores[-1][0]+start,
                                stores=len(stores), count=index+1, task=TAGS[index],
                                scan_sha256=sha256(str(readback[:-1]).encode()).hexdigest())
    return dict(tasks=tasks, launches=launches, acks=acks, grants=dict(grants), stalls=dict(stalls),
                pairs=dict(Counter(x[-1] for x in writes)),
                read_errors=sum(r[-1] == 2 for r in reads), write_errors=sum(w[4] == 2 for w in writes))
