"""RTLIL 1R1W storage shared by single-domain RAMs and async queues."""

from .rtlil_builder import Sig, const


def array(b, name, timing, depth, raddr, waddr, data, enable, mask=None):
    """Return the combinational word. Callers gate writes and invalid reads."""
    width = data.width
    word = b.wire(width)
    unknown = f"{width}'x"
    lo, hi = const(0), const(1)
    if mask is None:
        mask = const((1 << width) - 1, width)
    enables = b.mux(enable, mask, const(0, width))

    # Keep the read asynchronous and the word array uninitialized. Forwarding,
    # output registers and reset belong to the endpoint, not to the array.
    params = {
        "MEMID": f'"\\\\{name}"', "WIDTH": width, "ABITS": raddr.width,
        "SIZE": depth, "OFFSET": 0, "INIT": f"{depth * width}'x",
        "RD_PORTS": 1, "RD_CLK_ENABLE": lo, "RD_CLK_POLARITY": lo,
        "RD_ARST_VALUE": unknown, "RD_SRST_VALUE": unknown, "RD_INIT_VALUE": unknown,
        "RD_CE_OVER_SRST": lo, "RD_WIDE_CONTINUATION": lo,
        "RD_COLLISION_X_MASK": lo, "RD_TRANSPARENCY_MASK": lo,
        "WR_PORTS": 1, "WR_CLK_ENABLE": hi, "WR_CLK_POLARITY": const(int(timing.rising)),
        "WR_PRIORITY_MASK": lo, "WR_WIDE_CONTINUATION": lo,
    }
    pins = {
        "RD_ADDR": raddr, "RD_DATA": word, "RD_EN": hi,
        "RD_CLK": Sig("1'x", 1), "RD_ARST": lo, "RD_SRST": lo,
        "WR_ADDR": waddr, "WR_DATA": data, "WR_EN": enables, "WR_CLK": timing.clock,
    }
    b.cell("$mem_v2", params, pins, name=name)
    return word


def emit(b, name, ram, timing):
    r, w = ram.read, ram.write
    result = b.ref(r.name)
    ra, wa = b.expr(r.address), b.expr(w.address)
    data, we = b.expr(w.data), b.expr(w.enable)
    mask = b.expr(w.mask) if w.mask is not None else None
    if timing.reset is not None:
        running = b.invert(timing.reset) if timing.active_high else timing.reset
        we = b.binary("$and", we, running)

    # For a full address space the depth itself needs one extra bit.
    limit = None
    if ram.depth < 1 << ram.address_width:
        limit = const(ram.depth, ram.address_width)
        we = b.binary("$and", we, b.binary("$lt", wa, limit, 1))
    word = array(b, name, timing, ram.depth, ra, wa, data, we, mask)
    if limit is not None:
        word = b.mux(b.binary("$lt", ra, limit, 1), word, const(0, ram.width))
    if r.mode == "read_now":
        b.connect(result, word)
        return
    if r.mode == "read_new":
        collision = b.binary("$and", we, b.binary("$eq", ra, wa, 1))
        if mask is not None:
            written = b.binary("$and", data, mask)
            kept = b.binary("$and", word, b.invert(mask))
            data = b.binary("$or", written, kept)
        word = b.mux(collision, data, word)
    b.ff(result, b.mux(b.expr(r.enable), word, result), timing)
