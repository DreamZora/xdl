"""Independent command model. Reset timing is measured in rising edges, not rows."""

from itertools import product

from experiments.stage91.state.cases import Case


CONFIGS = ((1, 1), (8, 3), (17, 8))


def waveform(width, depth):
    high = (1 << width) - 1
    last = depth - 1

    # (request, write, address, data) per side. Keep nonzero data on unused pins.
    idle = (0, 1, 0, high)
    read = (1, 0, 0, high)
    write = (1, 1, 0, high)
    clear = (1, 1, 0, 0)

    def cycle(a, b, rst_n=1):
        for clk in (0, 1):
            yield (clk, rst_n, *a, *b)

    yield (0, 0, *write, *clear)
    for _ in range(3):
        yield (0, 1, *write, *clear)  # clock stopped
    yield from cycle(write, clear)
    yield (0, 0, *write, *clear)      # interrupt release
    yield from cycle(write, clear)
    yield from cycle(write, clear)
    yield from cycle(read, read)
    yield from cycle(write, clear)
    yield from cycle(read, read)
    yield from cycle(idle, clear)     # retry rejected B
    yield from cycle(read, read)
    yield from cycle(read, write)     # read old during write
    yield from cycle(clear, read)
    yield from cycle(read, read)
    yield from cycle(write, (1, 1, last, high))
    yield from cycle((1, 0, last, 0), read)
    yield (0, 1, *write, *clear)
    yield (1, 0, *write, *clear)      # reset assertion coincides with a write
    for _ in range(3):
        yield from cycle(read, read)

    addresses = range(1 << max(1, last.bit_length()))
    for i, (a, b, ma, mb) in enumerate(product(addresses, addresses, range(3), range(3))):
        yield from cycle((int(ma > 0), int(ma == 2), a, (i + 1) & high),
                         (int(mb > 0), int(mb == 2), b, (high - i) & high))
    yield from cycle(idle, idle)
    yield (0, 0, *idle, *idle)


def example(source, width, depth):
    events = []
    prev = 0
    edge = 0
    memory = {}
    zero = (0, 0, 0, 0, 0)
    outputs = zero
    for pins in waveform(width, depth):
        clk, rst_n, req_a, we_a, a, da, req_b, we_b, b, db = pins
        if not rst_n:
            memory.clear()
            edge = 0
            outputs = zero
        elif clk and not prev:
            edge += 1
            if edge > 2:
                ok_a = bool(req_a and a < depth)
                ok_b = bool(req_b and b < depth)
                if ok_a and we_a and we_b and a == b:
                    ok_b = False
                qa = memory.get(a, 0) if ok_a and not we_a else 0
                qb = memory.get(b, 0) if ok_b and not we_b else 0
                match = ok_a and ok_b and not (we_a or we_b) and qa == qb
                outputs = int(ok_a), int(ok_b), qa, qb, int(match)
                if ok_a and we_a:
                    memory[a] = da
                if ok_b and we_b:
                    memory[b] = db
        prev = clk
        ok_a, ok_b, qa, qb, equal = outputs
        events.append((pins, f"{ok_a} {ok_b} {qa:0{width}b} {qb:0{width}b} {equal}"))

    aw = max(1, (depth - 1).bit_length())
    ports = f"clk rst_n req_a we_a addr_a:{aw} data_a:{width} req_b we_b addr_b:{aw} data_b:{width}"
    return Case(f"pair_{width}_{depth}", source, ports, "ok_a ok_b q_a q_b equal_pair",
                events, args=("-P", f"W={width}", "-P", f"D={depth}"))
