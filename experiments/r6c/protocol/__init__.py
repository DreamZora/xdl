"""Pre-edge safety checks for the R6c aligned, non-exclusive AXI4 subset."""
from dataclasses import dataclass

_ADDRESS = dict(id=1, addr=32, len=8, size=3, burst=2)
PAYLOAD = {
    "aw": _ADDRESS,
    "w": dict(data=32, strb=4, last=1),
    "b": dict(id=1, resp=2),
    "ar": _ADDRESS,
    "r": dict(id=1, data=32, resp=2, last=1),
}


def _pin(pins, name, n, width=1):
    v = pins.get(name)
    if not isinstance(v, int) or not 0 <= v < 1 << width:
        raise ValueError(f"sample {n} {name}: expected {width} known bits, got {v}")
    return int(v)


def _validate(ch, p, ids, n):
    if p.get("id", 0) >= ids:
        raise ValueError(f"sample {n} {ch}id: {p['id']} outside {ids} configured IDs")
    if ch in ("aw", "ar"):
        for field, ok in (("burst", p["burst"] == 1), ("size", p["size"] == 2),
                          ("len", p["len"] < 4), ("addr", p["addr"] % 4 == 0)):
            if not ok:
                raise ValueError(f"sample {n} {ch}{field}: unsupported {p[field]}")
        if p["addr"] % 4096 + 4*(p["len"]+1) > 4096:
            raise ValueError(f"sample {n} {ch}addr: burst crosses 4 KiB at {p['addr']:#x}")
    elif ch == "w":
        masks = (1, 3, 7, 15) if p["last"] else (15,)
        if p["strb"] not in masks:
            raise ValueError(f"sample {n} wstrb: expected {masks}, got {p['strb']}")
    elif p["resp"] == 1:
        raise ValueError(f"sample {n} {ch}resp: EXOKAY outside non-exclusive subset")


@dataclass
class _Read:
    ident: int
    remaining: int


@dataclass
class _Write:
    # W carries no ID. The nth burst of data belongs to the nth address,
    # regardless of which one appears first. Both can partially fill a slot.
    ident: int | None = None
    length: int = 0
    words: int = 0
    last: bool = False

    def verify(self, aw, w, n):
        length = aw["len"]+1 if aw else self.length
        words = self.words + int(w is not None)
        last = w["last"] if w else self.last
        if words > 4 or (not last and words == 4):
            raise ValueError(f"sample {n} wlast: missing at fourth beat")
        if length and (words > length or last != (words == length)):
            raise ValueError(f"sample {n} wlast: {words} beats, LAST={int(last)}, expected {length}")


def _writes(queue, offered, fired, order, n):
    if not ("aw" in offered or "w" in offered):
        return
    # Check the current VALID offers even if stalled. Only accepted beats
    # consume capacity or advance the two independent cursors.
    queue.append(_Write())
    address = next(slot for slot in queue if slot.ident is None)
    data = next(slot for slot in queue if not slot.last)
    aw, w = offered.get("aw"), offered.get("w")
    if address is data:
        address.verify(aw, w, n)
    else:
        address.verify(aw, None, n)
        data.verify(None, w, n)
    if "aw" in fired:
        address.ident, address.length = aw["id"], aw["len"]+1
        if address.words:
            order["w_first"] += 1
    if "w" in fired:
        if not data.words and data.ident is not None:
            order["together" if address is data and "aw" in fired else "aw_first"] += 1
        data.words += 1
        data.last = bool(w["last"])
    if queue[-1].ident is None and not queue[-1].words:
        queue.pop()


def _response(queue, ch, p, fire, n):
    # Responses use the oldest accepted transaction of this ID. A same-edge
    # request or WLAST cannot establish the ancestry of an existing VALID.
    i = next((i for i, item in enumerate(queue) if item.ident == p["id"]), None)
    if i is None:
        raise ValueError(f"sample {n} {ch}id: no prior address for ID {p['id']}")
    item = queue[i]
    if ch == "b" and not item.last:
        raise ValueError(f"sample {n} bvalid: no prior WLAST for ID {p['id']}")
    if ch == "r" and p["last"] != (item.remaining == 1):
        raise ValueError(f"sample {n} rlast: ID {p['id']} has {item.remaining} beats left")
    if fire:
        if ch == "r":
            item.remaining -= 1
        if ch == "b" or p["last"]:
            queue.pop(i)
    return int(fire and i != 0)


def check(rows, *, depth=1, ids=1):
    """Consume (inputs, post, pre) rows from reset to drain. No timeout is assumed."""
    if any(type(x) is not int or x not in (1, 2) for x in (depth, ids)):
        raise ValueError("sample 1: expected depth and ids each in 1..2")
    reads, writes, held = [], [], {}
    handshakes = dict.fromkeys(PAYLOAD, 0)
    stalls, longest = handshakes.copy(), handshakes.copy()
    responses = {ch: dict.fromkeys(("00", "01", "10", "11"), 0) for ch in ("b", "r")}
    bypass = dict(b=0, r=0)
    order = dict(aw_first=0, w_first=0, together=0)
    cancelled, peak = dict(read=0, write=0), dict(read=0, write=0)
    resets = n = 0
    for n, (inputs, post, pre) in enumerate(rows, 1):
        if _pin(inputs, "rst", n):
            # Reset cancels even a possible handshake on this edge. Only
            # check DUT-side VALID pins, not noise injected by the peer.
            for ch in PAYLOAD:
                pin = ch+"valid"
                if pin not in inputs and pin in post and _pin(post, pin, n):
                    raise ValueError(f"sample {n} {pin}: asserted after reset")
            cancelled["read"] += len(reads)
            cancelled["write"] += len(writes)
            reads.clear()
            writes.clear()
            held.clear()
            resets += 1
            continue
        if not resets or pre is None:
            raise ValueError(f"sample {n}: missing initial reset or pre-edge pins")
        pins = inputs | pre
        offered, fired = {}, set()
        for ch, fields in PAYLOAD.items():
            valid, ready = _pin(pins, ch+"valid", n), _pin(pins, ch+"ready", n)
            if not valid:
                if ch in held:
                    raise ValueError(f"sample {n} {ch}valid: withdrawn since sample {held[ch][0]}")
                continue
            p = {k: _pin(pins, ch+k, n, width) for k, width in fields.items()}
            start, previous = held.get(ch, (n, p))
            for field in p:
                if p[field] != previous[field]:
                    raise ValueError(f"sample {n} {ch}{field}: changed under stall since sample {start}")
            _validate(ch, p, ids, n)
            offered[ch] = p
            if ready:
                held.pop(ch, None)
                handshakes[ch] += 1
                fired.add(ch)
            else:
                held[ch] = start, p
                stalls[ch] += 1
                longest[ch] = max(longest[ch], n-start+1)

        # Release old transactions first. This permits same-edge replacement
        # without allowing zero-cycle responses to new requests.
        for ch, queue in (("b", writes), ("r", reads)):
            if ch in offered:
                bypass[ch] += _response(queue, ch, offered[ch], ch in fired, n)
                if ch in fired:
                    responses[ch][f"{offered[ch]['resp']:02b}"] += 1
        if "ar" in fired:
            ar = offered["ar"]
            reads.append(_Read(ar["id"], ar["len"]+1))
        _writes(writes, offered, fired, order, n)
        for direction, queue in (("read", reads), ("write", writes)):
            if len(queue) > depth:
                raise ValueError(f"sample {n} {direction}: exceeded depth {depth}")
            peak[direction] = max(peak[direction], len(queue))
    if not resets:
        raise ValueError("sample 1 rst: empty trace")
    if reads or writes or held:
        raise ValueError(f"sample {n}: unfinished reads={len(reads)} writes={len(writes)} held={sorted(held)}")
    return dict(samples=n, resets=resets, cancelled=cancelled, peak=peak, handshakes=handshakes,
                stalls=stalls, longest_stall=longest, responses=responses,
                handshake_order=order, bypass_beats=bypass)
