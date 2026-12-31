"""Flat bit-set reference independent of the two-level Xumi priority encoder."""
from types import SimpleNamespace

MASK = 0xffffffff


def design(banks=32):
    domain = SimpleNamespace(clock="clk", reset="rst", edge="rising", active_high=True,
                             async_sync=False)
    inputs = dict(clk=1, rst=1, bank=5, configure=1, mask=32, claim=1)
    inputs.update({f"events{i}": 32 for i in range(banks)})
    outputs = dict(pending=32, enabled=32, irq=1, winner=10, accepted=1)
    top = SimpleNamespace(name="IrqTree", inputs=inputs, outputs=outputs,
                          latch=None, domains={"default": domain})
    graph = dict(IrqTree={f"group{i}": "IrqBank" for i in range(banks)},
                 IrqBank={f"line{i}": "IrqCell" for i in range(32)}, IrqCell={})
    return top, graph, {}


def suite(banks=32, quick=True):
    if type(banks) is not int or not 1 <= banks <= 32:
        raise ValueError("expected 1 to 32 banks")
    rows, claims = [], []
    pending = enabled = 0
    sources = 32*banks
    limit = (1 << sources) - 1

    def tick(bank=0, *, pulse=0, mask=None, claim=0, rst=0):
        nonlocal pending, enabled
        pins = dict(rst=rst, bank=bank, configure=int(mask is not None), mask=mask or 0, claim=claim)
        pins.update({f"events{i}": pulse >> (32*i) & MASK for i in range(banks)})
        shift = 32*bank

        def observe():
            eligible = enabled & pending
            winner = (eligible & -eligible).bit_length() - 1
            return dict(pending=pending >> shift & MASK, enabled=enabled >> shift & MASK,
                        irq=int(bool(eligible)), winner=max(0, winner),
                        accepted=int(bool(eligible) and claim))

        before = observe()
        if rst:
            pending = enabled = 0
        else:
            if before["accepted"]:
                claims.append(before["winner"])
                pending &= ~(1 << before["winner"])
            if bank < banks and mask is not None:
                enabled = (enabled & ~(MASK << shift)) | (mask << shift)
            pending |= pulse
        rows.append((pins, observe(), before))

    # Last source pending under reset masks, plus source zero. Unmask and
    # pop the high end first. Exercise set/claim overlap on source zero.
    tick(rst=1)
    tick(banks-1, pulse=1 | (1 << (sources-1)), claim=1)
    tick(banks-1, mask=1 << 31)
    tick(0, mask=1, claim=1)
    tick(0, pulse=1, claim=1)
    tick(0, claim=1)
    tick(31, claim=1, mask=MASK)
    tick(0, pulse=limit)
    tick(banks-1, rst=1, claim=1, mask=MASK, pulse=limit)

    if not quick:
        # Give each input a unique signature. In ten independent snapshots
        # the bits seen at each readback position must spell its source ID.
        for bit in range((sources-1).bit_length()):
            tag = sum(1 << i for i in range(sources) if i >> bit & 1)
            for i in range(banks):
                tick(i, pulse=tag if not i else 0)
            tick(rst=1)
        # Distinct masks and pending words expose swapped banks even if a
        # complete numbered sweep through a symmetric state would not.
        pattern = sum((0x80000001 ^ (0x13579bdf*i & MASK)) << (32*i) for i in range(banks))
        tick(pulse=pattern)
        for i in range(banks):
            tick(i, mask=1 << i)
        for i in reversed(range(banks)):
            tick(i)
        tick(rst=1)
        tick(pulse=limit)
        for i in reversed(range(banks)):
            tick(i, mask=MASK)
        start = len(claims)
        for i in range(sources):
            tick(i//32, claim=1)
        if claims[start:] != list(range(sources)):
            raise ValueError("priority or coverage drift")
        for i in range(banks):
            tick(i, claim=1)
        tick(rst=1)

    return rows, dict(banks=banks, sources=sources, claims=len(claims),
                      distinct_winners=len(set(claims)), resets=sum(p["rst"] for p, _, _ in rows))
