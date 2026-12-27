"""Count physical ROM transactions separately from useful work on each clock."""

from collections import Counter
from hashlib import sha256
import json

from ...mcu.audit import ROM
from ...stage8b.mcu import SIZE


def physical(rows):
    """Match every ROM request to its actual leaf response, including discarded data."""
    pending = None
    result = []
    for n, (_, _, pins) in enumerate(rows[1:], 2):
        if pins["s0_arvalid"] and pins["s0_arready"]:
            address = pins["s0_araddr"]
            if pending or address % 4 or not ROM <= address < ROM + SIZE:
                raise ValueError(f"sample {n}: overlapping or invalid ROM request")
            pending = n, address
        if pins["s0_rvalid"] and pins["s0_rready"]:
            if not pending or pending[0] + 1 != n or pins["s0_rresp"]:
                raise ValueError(f"sample {n}: unexpected ROM response")
            start, address = pending
            result.append((start, n, address, pins["s0_rdata"]))
            pending = None
    if pending:
        raise ValueError("undrained ROM request")
    return result


def classify(transfers, discarded):
    """A discarded core request must enclose exactly one distinct ROM transaction."""
    lost, reasons = set(), Counter()
    for event in discarded:
        matches = [(start, address) for start, end, address, _ in transfers
                   if event["issue"] <= start < end <= event["response"]]
        if (len(matches) != 1 or matches[0][0] in lost or matches[0][1] != event["address"]
                or event["reason"] not in ("redirect", "interrupt")):
            raise ValueError(f"unmatched or duplicate discarded fetch {event}")
        lost.add(matches[0][0])
        reasons[event["reason"]] += 1
    kept = [(addr, word) for start, _, addr, word in transfers if start not in lost]
    return kept, dict(reasons)


def metrics(rows, trace, *, overlap=0, discarded=()):
    """Only the successful logging programs have one useful fetch per retirement."""
    transfers = physical(rows)
    useful, causes = classify(transfers, discarded)
    completed = [(e.payload[1], e.payload[3]) for e in trace.events
                 if e.kind == "transfer" and e.payload[0] == "F"]
    retired = [(pins["pc"], pins["insn"]) for _, _, pins in rows[1:] if pins["retire"]]
    if not retired or useful != completed or useful != retired:
        raise ValueError("ordered ROM responses, useful fetches and retired words differ")
    if not len(discarded) <= overlap <= len(retired):
        raise ValueError("inconsistent issue and retirement overlap")
    addresses = {addr for _, _, addr, _ in transfers}
    encoded = json.dumps(transfers, separators=(",", ":")).encode()
    return dict(samples=len(rows), retired=len(retired), ipc=round(len(retired)/len(rows), 6),
                physical=len(transfers), repeated=len(transfers)-len(addresses),
                discarded=len(discarded), causes=causes, overlap=overlap,
                rom_trace_sha256=sha256(encoded).hexdigest())
