"""Open-loop AXI4-Lite manager and a byte-addressed peripheral scoreboard."""

BASE, CLEAR, FAULT = 0x1000, 0x1004, 0x1008
OKAY, SLVERR, DECERR = 0, 2, 3
INPUTS = dict(rst=1, awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
              bready=1, arvalid=1, araddr=32, arprot=3, rready=1)
OUTPUTS = dict(awready=1, wready=1, bvalid=1, bresp=2,
               arready=1, rvalid=1, rdata=32, rresp=2, image=32, effects=16)


def pins(*, aw=None, w=None, ar=None, bready=0, rready=0, rst=0, prot=0):
    # Deliberately drive unrelated payloads after each accepted channel.
    word, mask = (0xBAD00BAD, 15) if w is None else w
    return dict(rst=rst, awvalid=int(aw is not None), awaddr=FAULT if aw is None else aw,
                awprot=prot, wvalid=int(w is not None), wdata=word, wstrb=mask,
                bready=bready, arvalid=int(ar is not None), araddr=FAULT if ar is None else ar,
                arprot=prot ^ 7, rready=rready)


def stimulus():
    # Absolute schedule, independent of DUT/scoreboard outputs.
    yield pins(rst=1)
    yield pins()
    yield pins(aw=BASE, w=(0x12345678, 15), ar=BASE)
    # Hold the next requests through a blocked B and R, their handshakes
    # and the first new opportunity to accept them.
    for ready in (0, 0, 0, 1, 0):
        yield pins(aw=BASE, w=(0xAABBCCDD, 5), ar=CLEAR, bready=ready, rready=ready)
    # R holds the old value while another write completes. Then B stalls
    # while reads see first the new word and then the cleared register.
    yield pins(bready=1)
    yield pins(w=(0xDEADBEEF, 10))
    yield pins()
    yield pins(aw=BASE, rready=1)
    yield pins(ar=CLEAR)
    yield pins(rready=1)
    yield pins(ar=BASE)
    yield pins(rready=1, bready=1)

    # Cross all masks with each AW/W delivery order. The first channel's
    # payload disappears immediately after it is accepted.
    for order in range(3):
        for mask in range(16):
            word = 0xA5C3691E ^ (mask * 0x11111111) ^ (order * 0x01010101)
            aw = dict(aw=BASE, prot=mask & 7)
            w = dict(w=(word, mask))
            if order == 0:
                yield pins(**aw, **w)
            else:
                first, second = (aw, w) if order == 1 else (w, aw)
                yield pins(**first)
                for _ in range(mask % 4):
                    yield pins()
                yield pins(**second)
            yield pins(ar=BASE)
            yield pins(bready=1, rready=1)

    # No byte select can turn an illegal destination into a valid write.
    for address in (CLEAR, FAULT, BASE + 1, 0x80001000):
        for mask in (0, 15):
            yield pins(aw=address, w=(0xFFFFFFFF, mask), ar=address)
            yield pins()
            yield pins(rready=1, bready=1)

    # Cancel either unpaired half. A fresh, different access must work
    # immediately after reset. Finally cancel two pending responses.
    for half in (dict(aw=FAULT), dict(w=(0xFFFFFFFF, 15))):
        yield pins(**half)
        yield pins(rst=1)
        yield pins()
        yield pins(aw=BASE, w=(0xC0FFEE, 15))
        yield pins(bready=1, ar=CLEAR)
        yield pins(rready=1)
    yield pins(aw=BASE, w=(123, 15), ar=FAULT)
    yield pins(rst=1, bready=1, rready=1)
    yield pins()
    yield pins(ar=BASE)
    yield pins(rready=1)


def vectors():
    memory = bytearray(4)
    effects = 0
    address = payload = write_reply = read_reply = None

    def status():
        code, data = read_reply or (OKAY, 0)
        return dict(awready=int(address is None and write_reply is None),
                    wready=int(payload is None and write_reply is None),
                    bvalid=int(write_reply is not None), bresp=write_reply or OKAY,
                    arready=int(read_reply is None), rvalid=int(read_reply is not None),
                    rresp=code, rdata=data, image=int.from_bytes(memory, "little"),
                    effects=effects)

    for index, p in enumerate(stimulus()):
        old = status() if index else dict.fromkeys(OUTPUTS, 0)
        if p["rst"]:
            memory[:] = bytes(4)
            effects = 0
            address = payload = write_reply = read_reply = None
        else:
            if p["bready"]:
                write_reply = None
            if p["rready"]:
                read_reply = None
            if old["arready"] and p["arvalid"]:
                addr = p["araddr"]
                if addr in (BASE, CLEAR):
                    read_reply = OKAY, int.from_bytes(memory, "little")
                    if addr == CLEAR:
                        memory[:] = bytes(4)
                        effects += 1
                else:
                    read_reply = (SLVERR if addr == FAULT else DECERR), 0
            if old["awready"] and p["awvalid"]:
                address = p["awaddr"]
            if old["wready"] and p["wvalid"]:
                payload = p["wdata"].to_bytes(4, "little"), p["wstrb"]
            if address is not None and payload is not None:
                if address == BASE:
                    write_reply = OKAY
                    word, mask = payload
                    for i, byte in enumerate(word):
                        if mask & (1 << i):
                            memory[i] = byte
                    effects += int(mask != 0)
                else:
                    write_reply = SLVERR if address in (CLEAR, FAULT) else DECERR
                address = payload = None
            effects %= 1 << 16
        yield p, status(), old
