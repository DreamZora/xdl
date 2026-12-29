"""Small self-checking local-port sequence for a generated register bank."""
import json

from . import Map


def vectors(table: Map):
    regs = {r.offset: r for r in table.registers}
    state = {r.name: r.reset for r in regs.values() if r.access != "ro"}
    inputs = {f"hw_{r.name}": r.mask for r in regs.values() if r.access == "ro"}
    inputs.update({f"set_{r.name}": 0 for r in regs.values() if r.access in ("rc", "w1c")})

    def step(addr, *, rst=0, wr=0, data=0, lanes=0, ready=1, **sets):
        pins = dict(req=1-rst, rst=rst, wr=wr, addr=addr, wdata=data, wstrb=lanes,
                    ready=ready, **(inputs | sets))
        reg = regs.get(addr)
        ack = pins["req"] & ready
        err = int(ack and (reg is None or (wr and not reg.writable)))

        def view():
            result = dict(ack=ack, err=err, rdata=0)
            if ack and not wr and reg:
                result["rdata"] = (pins[f"hw_{reg.name}"] if reg.access == "ro"
                                   else state[reg.name])
            result.update({f"q_{name}": n for name, n in state.items()})
            return result

        row = dict(inputs=pins)
        if not rst:
            row["before"] = view()
        if ack and not err:
            if wr:
                old = state[reg.name]
                for i in range(4):
                    if (lanes >> i) & 1:
                        mask = 0xff << (8 * i)
                        if reg.access == "rw":
                            old = old & ~mask | data & mask
                        else:
                            old &= ~(data & mask)
                state[reg.name] = old & reg.mask
            elif reg.access == "rc":
                state[reg.name] = 0
        for r in regs.values():
            if r.access in ("rc", "w1c"):
                state[r.name] |= pins[f"set_{r.name}"]
        row["expect"] = view()
        return json.dumps(row, separators=(",", ":")) + "\n"

    yield step(0, rst=1)
    yield step(1)  # An unaligned read must fail, even when offset zero exists.
    for r in regs.values():
        yield step(r.offset)
        write = dict(wr=1, data=r.mask ^ r.reset, lanes=1)
        if r.access in ("rc", "w1c"):
            # Keep the same command through a stall, even on the denied RC write.
            yield step(r.offset, ready=0, **write, **{f"set_{r.name}": r.mask})
        yield step(r.offset, **write)
        yield step(r.offset)
        yield step(r.offset)
