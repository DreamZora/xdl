"""Map handshake channels to single-bit gates and explicit synchronizer stages."""


def synchronize(net, name, clock, value):
    meta = net.wire(name + "_meta", len(value), sync=True)
    seen = net.wire(name, len(value), sync=True)
    net.dff(clock, value, meta, init=0)
    net.dff(clock, meta, seen, init=0)
    return seen


def pointer(net, name, clock, bits, advance):
    from .gates import constant

    binary = net.wire(name, bits)
    gray = net.wire(name + "_gray", bits)
    # Advance only after a handshake. Register the Gray code before crossing.
    inc = net.add(binary, constant(1, bits))
    next_binary = net.choose(advance, binary, inc)
    next_gray = tuple(net.xor(a, b) for a, b in zip(next_binary, next_binary[1:])) + next_binary[-1:]
    net.dff(clock, next_binary, binary, init=0)
    net.dff(clock, next_gray, gray, init=0)
    return binary, gray


def emit(net, name, ch, timing, expr):
    src, dst = timing[ch.source], timing[ch.destination]
    base = f"xumi${name}$cdc$"
    src_up, dst_up = net.not_(src.reset), net.not_(dst.reset)
    remote_dst, = synchronize(net, base + "dst_up", src, (dst_up,))
    remote_src, = synchronize(net, base + "src_up", dst, (src_up,))
    src_active = net.and_(src_up, remote_dst)
    dst_active = net.and_(dst_up, remote_src)

    ready, = net.signal(name + ".ready")
    valid, = net.signal(name + ".valid")
    push = net.and_(ready, expr[ch.offer][0])
    pop = net.and_(valid, expr[ch.accept][0])

    if ch.mode == "event_bridge":
        req = net.wire(base + "req", 1)
        ack = net.wire(base + "ack", 1)
        seen_req = synchronize(net, base + "seen_req", dst, req)
        seen_ack = synchronize(net, base + "seen_ack", src, ack)
        net.dff(src, (net.xor(req[0], push),), req, init=0)
        net.dff(dst, net.choose(pop, ack, seen_req), ack, init=0)
        space = net.equal(req, seen_ack)
        pending = net.xor(seen_req[0], ack[0])
    else:
        bits = ch.depth.bit_length()
        w, w_gray = pointer(net, base + "w", src, bits, push)
        r, r_gray = pointer(net, base + "r", dst, bits, pop)
        seen_w = synchronize(net, base + "seen_w", dst, w_gray)
        seen_r = synchronize(net, base + "seen_r", src, r_gray)
        # Binary pointers one lap apart differ in the two highest Gray bits.
        full_at = seen_r[:-2] + tuple(net.not_(bit) for bit in seen_r[-2:])
        space = net.not_(net.equal(w_gray, full_at))
        pending = net.not_(net.equal(r_gray, seen_w))
        word = net.memory(base + "words", src, w[:-1], expr[ch.payload], (push,) * ch.width, r[:-1])
        net.connect(name + ".data", tuple(net.and_(valid, bit) for bit in word))

    net.connect(name + ".ready", (net.and_(src_active, space),))
    net.connect(name + ".valid", (net.and_(dst_active, pending),))
