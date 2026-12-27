"""Master-driven split handshakes. Cases supply explicit read values and error codes."""
from ...conv.reference import fixtures
from ..engine.model import Engine
from . import BASE, DEBUG, FINISH, INPUTS, OUTPUTS

OK, ERR = 0, 2
TAGS = (0xFEED1234, 0xBEEF5678)


def payloads(case, tail):
    """Little-endian words, with nonzero padding even on masked lanes."""
    for offset, source, mask in ((0x100, case.pixels, 1), (0x200, case.weights, tail)):
        data = bytes(v & 255 for v in source)
        for i in range(0, len(data), 4):
            fragment = data[i:i+4]
            value = int.from_bytes(fragment.ljust(4, b"\xA5"), "little")
            yield offset+i, value, mask if len(fragment) < 4 else 15


class Host:
    def __init__(self):
        self.engine = Engine()
        self.aw = self.w = self.b = self.r = None
        self.rows, self.launches, self.boundaries = [], [], {}

    def observe(self, engine):
        resp, data = self.r or (OK, 0)
        return dict(awready=int(self.aw is None and self.b is None),
                    wready=int(self.w is None and self.b is None),
                    bvalid=int(self.b is not None), bresp=self.b or 0,
                    arready=int(self.r is None), rvalid=int(self.r is not None),
                    rresp=resp, rdata=data, **{k: engine[k] for k in DEBUG})

    def edge(self, *, aw=None, w=None, ar=None, expect_b=None, expect_r=None,
             bready=0, rready=0, rst=0):
        # Poison invalid payloads so that addresses and strobes really need storage.
        data, mask = w if w is not None else (0xCAFEBABE, 0)
        pins = dict.fromkeys(INPUTS, 0)
        pins.update(rst=rst, awvalid=int(aw is not None), awaddr=BASE+aw if aw is not None else 3,
                    wvalid=int(w is not None), wdata=data, wstrb=mask,
                    arvalid=int(ar is not None), araddr=BASE+ar if ar is not None else 7,
                    bready=bready, rready=rready)
        old = self.observe(self.engine.observe(dict(clear=0, index=0)))
        controls = dict(rst=rst, clear=0, load=0, offset=0, data_in=0, index=(pins["araddr"]//4) % 256)
        if rst:
            self.aw = self.w = self.b = self.r = None
        else:
            if old["bvalid"] and bready:
                self.b = None
            if old["rvalid"] and rready:
                self.r = None
            if old["awready"] and aw is not None:
                self.aw = aw
            if old["wready"] and w is not None:
                self.w = w
            pair = self.aw is not None and self.w is not None
            take_r = ar is not None and old["arready"]
            if pair != (expect_b is not None) or bool(take_r) != (expect_r is not None):
                raise ValueError(f"missing or spurious handshake at sample {len(self.rows)+1}")
            if take_r:
                self.r = expect_r
            if pair:
                if expect_b == OK:
                    value, _ = self.w
                    if self.aw == 0 and value == 1:
                        controls["clear"] = 1
                        self.launches.append(len(self.rows)+1)
                    if self.aw >= 0x100:
                        controls.update(load=1, offset=self.aw, data_in=value)
                self.b = expect_b
                self.aw = self.w = None
        _, after, before = self.engine.step(controls)
        self.rows.append((pins, self.observe(after),
                          old if before is not None else dict.fromkeys(OUTPUTS, 0)))

    def write(self, address, data, mask=15, *, resp=OK, lead="", hold=0, simultaneous=None):
        word = (data, mask)
        if lead == "aw":
            self.edge(aw=address)
            self.edge()
            address = None
        if lead == "w":
            self.edge(w=word)
            self.edge()
            word = None
        read = {} if simultaneous is None else dict(ar=simultaneous[0], expect_r=simultaneous[1:])
        self.edge(aw=address, w=word, expect_b=resp, **read)
        for _ in range(hold):
            self.edge()
        self.edge(bready=1, rready=1)

    def read(self, addr, data=0, *, code=OK, hold=0):
        self.edge(ar=addr, expect_r=(code, data))
        for _ in range(hold):
            self.edge()
        self.edge(rready=1)

    def begin(self):
        self.edge(rst=1)
        # One isolated address, one isolated data word and two stalled replies.
        self.edge(aw=12)
        self.edge(rst=1, w=(123, 15))
        self.edge(w=(321, 15))
        self.edge(rst=1, aw=12)
        self.edge(aw=12, w=(0xABC, 15), ar=12, expect_b=OK, expect_r=(OK, 0))
        self.edge(rst=1)
        self.read(12)
        for address in (4, 8, 16):
            self.read(address)
            self.write(address, 0, resp=ERR)
        for address in (0, 1, 0x100, 0x200, 0x400, 0x800, 0x1004, 0x10000C):
            self.read(address, code=ERR, hold=1)
        for address, data, mask in ((0, 1, 15), (0, 2, 15), (0, 3, 15), (12, 0, 7),
                                    (13, 0, 15), (0x100C, 1, 15), (0x1100, 1, 15),
                                    (0x104, 1, 15), (0x200, 1, 15), (0x100, 1, 0)):
            self.write(address, data, mask, resp=ERR)
        # Both new requests stay asserted through the old replies' final edge.
        self.edge(aw=12, w=(0xABC, 15), ar=12, expect_r=(OK, 0), expect_b=OK)
        for ready in (0, 0, 1):
            self.edge(aw=12, w=(0, 15), ar=12, bready=ready, rready=ready)
        self.edge(aw=12, w=(0, 15), ar=12, expect_b=OK, expect_r=(OK, 0xABC))
        self.edge(rready=1)
        self.read(12)  # R makes progress despite B backpressure.
        self.edge(bready=1)

    def load(self, case, which):
        self.write(12, TAGS[which], lead="w", hold=3)
        for i, (offset, value, mask) in enumerate(payloads(case, (7, 15)[which])):
            if i in (1, 48):
                self.write(offset-4, 0, resp=ERR)  # Duplicate or gap in the upload.
                self.write(0, 1, resp=ERR)
            if mask == 1:
                self.write(offset, 0, 15, resp=ERR, lead="aw")
            if offset == 0x284:
                self.write(offset, 0, 3, resp=ERR, lead="w")
            self.write(offset, value, mask, lead=("", "w", "aw")[i % 3], hold=int(i % 11 == 0))
        self.write(0x288, 0, resp=ERR)
        self.write(0, 1, 1, resp=ERR)

    def run(self, case, which):
        number = TAGS[which]
        self.load(case, which)
        self.write(0, 1, lead="aw" if which else "w", hold=5, simultaneous=(4, OK, 0))
        start = self.launches[-1]
        self.read(4, 1)
        self.read(8, which)
        self.read(12, number)
        self.read(16, TAGS[0] if which else 0)
        self.read(0x400, code=ERR)
        self.read(0x800, code=ERR)
        for offset, data in ((0, 1), (0, 2), (12, 0xFFFF), (0x100, 1)):
            self.write(offset, data, resp=ERR, hold=2)
        self.read(12, number)
        while len(self.rows) < start + FINISH-2:
            self.edge()
        # Final RAM write then status publication. Read either side of the edge.
        self.edge(aw=0, w=(1, 15), expect_b=ERR)
        self.edge(ar=4 if which else 0x400, expect_r=(OK, 1) if which else (ERR, 0))
        self.edge()
        self.edge(bready=1)
        self.edge(rready=1)
        self.read(4, 2)
        self.read(8, which+1)
        self.read(16, number)
        self.write(0, 1, resp=ERR)
        self.write(12, 99, resp=ERR)
        self.write(0x100, 0, resp=ERR)
        for bad in (0x400+175*4, 0x800+175*4, 0x401, 0x1400):
            self.read(bad, code=ERR)
        self.boundaries[case.name] = dict(launch=start, status=start+FINISH, scan=len(self.rows)+1)
        for i in reversed(range(175)):
            self.read(0x400+4*i, case.sums[i] & 0xFFFFFFFF, hold=2 if i == 174 else 0)
            self.read(0x800+4*i, case.quantized[i] & 255, hold=3 if not i else 0)
        # Keep the last legal read of the old task outstanding across ACK.
        self.edge(ar=0x400, expect_r=(OK, case.sums[0] & 0xFFFFFFFF))
        self.write(0, 2, hold=2)
        self.read(4)
        self.read(8, which+1)
        self.read(16, number)
        self.read(0x400, code=ERR)
        self.read(0x800, code=ERR)
        self.write(0, 1, resp=ERR)
        self.write(0x200, 1, resp=ERR)


def schedule():
    host = Host()
    host.begin()
    mixed, probe, _ = fixtures()
    for which, case in enumerate((mixed, probe)):
        host.run(case, which)
    host.load(mixed, 0)
    host.write(0, 1)
    for _ in range(148):
        host.edge()
    host.edge(rst=1)
    host.read(4)
    host.read(8)
    host.read(16)
    host.read(0x400, code=ERR)
    host.write(0, 1, resp=ERR)
    return host


VECTORS = "1c2a253b4eafd4837f1701ac2884dda96b0d8281ea29cf42052a24f5f2e5b6aa"
FIRST = {
    "accept_under_b": (6, "after", "awready", 0, 1),
    "start_unloaded": (46, "after", "bresp", 2, 0),
    "lose_w_mask": (77, "after", "bresp", 0, 2),
    "pixel_mask": (249, "after", "bresp", 2, 0),
    "duplicate_start": (403, "after", "bresp", 2, 0),
    "early": (2546, "after", "rdata", 0, 0xFFFF77BF),
    "wrong_tag": (2554, "after", "rdata", TAGS[0], 0),
    "stale": (3286, "after", "rdata", 0, 0xFFFF77BF),
}
