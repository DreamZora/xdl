"""Lower handshake channels to registered local state and two-stage crossings."""

from .rtlil_builder import cat, const
from .rtlil_memory import array


def synchronize(b, name, value, timing):
    meta = b.wire(value.width, name + "_meta", sync=True)
    seen = b.wire(value.width, name, sync=True)
    b.ff(meta, value, timing)
    b.ff(seen, meta, timing)
    return seen


def pointer(b, name, bits, advance, timing):
    # Both representations sample the same next value on the same edge.
    addr = b.wire(bits, name)
    gray = b.wire(bits, name + "_gray")
    incremented = b.binary("$add", addr, const(1, bits))
    shifted = cat(const(0), b.part(incremented, 1, bits - 1))
    encoded = b.binary("$xor", incremented, shifted)
    b.ff(addr, b.mux(advance, incremented, addr), timing)
    b.ff(gray, b.mux(advance, encoded, gray), timing)
    return b.part(addr, 0, bits - 1), gray


def emit(b, name, channel, clocks):
    src = clocks[channel.source]
    dst = clocks[channel.destination]
    prefix = f"xumi${name}$cdc$"
    ready, valid = b.ref(name + ".ready"), b.ref(name + ".valid")
    push = b.binary("$and", ready, b.expr(channel.offer))
    pop = b.binary("$and", valid, b.expr(channel.accept))
    # The shared release chains produce active-high local resets.
    src_up, dst_up = b.invert(src.reset), b.invert(dst.reset)
    can_send = b.binary("$and", src_up, synchronize(b, prefix + "dst_up", dst_up, src))
    can_read = b.binary("$and", dst_up, synchronize(b, prefix + "src_up", src_up, dst))

    if channel.mode == "event_bridge":
        req = b.wire(1, prefix + "req")
        ack = b.wire(1, prefix + "ack")
        seen_req = synchronize(b, prefix + "seen_req", req, dst)
        seen_ack = synchronize(b, prefix + "seen_ack", ack, src)
        b.ff(req, b.mux(push, b.invert(req), req), src)
        b.ff(ack, b.mux(pop, seen_req, ack), dst)
        space = b.binary("$eq", req, seen_ack)
        available = b.binary("$ne", seen_req, ack)
    else:
        bits = channel.depth.bit_length()
        wa, w = pointer(b, prefix + "w", bits, push, src)
        ra, r = pointer(b, prefix + "r", bits, pop, dst)
        seen_r = synchronize(b, prefix + "seen_r", r, src)
        seen_w = synchronize(b, prefix + "seen_w", w, dst)
        # One lap toggles exactly the two most significant Gray bits.
        full = b.binary("$xor", seen_r, const(3 << (bits - 2), bits))
        space = b.binary("$ne", w, full, 1)
        available = b.binary("$ne", r, seen_w, 1)
        word = array(b, prefix + "words", src, channel.depth,
                     ra, wa, b.expr(channel.payload), push)
        b.connect(b.ref(name + ".data"), b.mux(valid, word, const(0, channel.width)))
    b.connect(ready, b.binary("$and", can_send, space))
    b.connect(valid, b.binary("$and", can_read, available))
