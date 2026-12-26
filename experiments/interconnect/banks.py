"""Scale workload with independently addressed, stateful AXI register banks."""
from ..axi_lite import protocol
from .model import Fabric


def _operations(count):
    # Fill *all* locations before reading. Low bytes encode unique bank IDs
    # even when the mask selects a mixture of the old and new words.
    words = []
    for i in range(count):
        words.append(0x10203001 + i)
        yield i, i % 2, dict(awvalid=1, awaddr=0x1000 + 16*i,
                             wvalid=1, wdata=words[i], wstrb=15), dict(bvalid=1, bresp=0)
    for i in reversed(range(count)):
        new = 0xAABBCC81 + i
        mask = i % 16
        yield i, 1-i%2, dict(awvalid=1, awaddr=0x1000 + 16*i,
                             wvalid=1, wdata=new, wstrb=mask), dict(bvalid=1, bresp=0)
        old = bytearray(words[i].to_bytes(4, "little"))
        for lane, byte in enumerate(new.to_bytes(4, "little")):
            if mask & (1 << lane):
                old[lane] = byte
        words[i] = int.from_bytes(old, "little")
    # Check the two device-local error offsets before testing the saved words.
    last = 0x1000 + 16*(count - 1)
    for owner, offset, code in ((0, 8, 2), (1, 12, 3)):
        read = dict(arvalid=1, araddr=last + offset)
        yield count-1, owner, read, dict(rvalid=1, rresp=code, rdata=0)
    # Read every word, clear only even banks, then verify both the clears and
    # their untouched neighbors. The other master performs the destructive pass.
    for sweep in range(3):
        if sweep == 1:
            # DATA writes all have offset zero. With those alone, an AWADDR
            # miswired to an idle neighbor (also zero) is invisible after rebasing.
            for i in range(count):
                yield i, i % 2, dict(awvalid=1, awaddr=0x1004 + 16*i,
                                     wvalid=1, wdata=0xBAD, wstrb=15), dict(bvalid=1, bresp=2)
        for i in range(count):
            clear = sweep == 1 and i % 2 == 0
            addr = 0x1000 + 16*i + (4 if clear else 0)
            read = dict(arvalid=1, araddr=addr)
            yield i, (i+sweep) % 2, read, dict(rvalid=1, rresp=0, rdata=words[i])
            if clear:
                words[i] = 0


def _port(pins, prefix):
    return {p.removeprefix(prefix): value for p, value in pins.items() if p.startswith(prefix)}


def suite(count=48):
    """Each transfer has five edges: enqueue, grant, target request, reply, delivery."""
    if not 1 <= count <= 127:
        raise ValueError("bank workload requires 1..127 unique nonzero 7-bit IDs")
    fabric = Fabric(2, [(0x1000 + 16*i, 16) for i in range(count)])
    host = {p: int(p.endswith(("rready", "bready"))) for p in fabric.inputs if p.startswith("m")}
    devices = {p: int(p.endswith("ready")) for p in fabric.inputs if p.startswith("s")}
    outputs = [p for p in fabric.widths if p.startswith("m")]
    rows = []

    def tick(rst=0, **updates):
        ins, after, before = fabric.step(dict(host, rst=rst) | devices | updates)
        external = {p: ins[p] for p in host}
        rows.append((dict(external, rst=rst), {p: after[p] for p in outputs},
                     {p: before[p] for p in outputs}))
        return before

    tick(rst=1)
    for i, owner, request, reply in _operations(count):
        m, s = f"m{owner}_", f"s{i}_"
        tick(**{m + p: value for p, value in request.items()})
        tick()
        issued = tick()
        if any(issued[s + p] != value for p, value in request.items()):
            raise ValueError(f"sample {len(rows)}: expected request to bank {i}: {request}")
        # AxiDevice accepts both halves of each write together here. No next
        # request is permitted while the single registered response is valid.
        busy = dict(awready=0, wready=0) if "bvalid" in reply else dict(arready=0)
        tick(**{s + p: value for p, value in (busy | reply).items()})
        result = tick()
        if any(result[m + p] != value for p, value in reply.items()):
            raise ValueError(f"sample {len(rows)}: expected m{owner} bank {i} reply {reply}")

    transfers = {}
    for prefix in ("m0_", "m1_"):
        local = ((dict(_port(inputs, prefix), rst=inputs["rst"]),
                  _port(after, prefix), _port(before, prefix)) for inputs, after, before in rows)
        transfers[prefix.removesuffix("_")] = protocol.check(local, single=True)["handshakes"]
    return rows, dict(banks=count, writes=3*count, denied_writes=count, reads=3*count+2, masks=min(count+1, 16),
                      clears=(count+1)//2, sentinels=count//2, handshakes=transfers)
