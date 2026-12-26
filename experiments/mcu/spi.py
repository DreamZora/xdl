"""APB/SPI controller oracle and independent mode-0 peer on the package pins."""

INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32,
              pstrb=4, pprot=3, miso=1)
OUTPUTS = dict(pready=1, pslverr=1, prdata=32, sclk=1, mosi=1, cs_n=1, spi_irq=1)
GRAPH = {"ApbSpi": {}}


class Model:
    """Compute pins by elapsed clocks since launch, with unshifted source data."""

    def __init__(self):
        self.age = None
        self.byte = self.result = self.done = 0
        self.samples = []

    def outputs(self, inputs):
        busy = self.age is not None
        status = self.done + 2 * int(busy)
        idle = not (inputs["psel"] and inputs["penable"])
        addr = inputs["paddr"]
        if inputs["pwrite"]:
            ok = inputs["pstrb"] == 15 and (addr == 12 or (addr == 0 and not busy))
            value = 0
        else:
            ok = inputs["pstrb"] == 0 and addr in (4, 8)
            value = status if addr == 4 else self.result
        clk = pin = 0
        if busy and self.age < 32:
            clk = (self.age % 4) // 2
            pin = (self.byte >> (7 - self.age // 4)) & 1
        return dict(pready=1, pslverr=int(not idle and not ok),
                    prdata=value if ok and not idle else 0,
                    sclk=clk, mosi=pin, cs_n=int(not busy), spi_irq=self.done)

    def step(self, inputs):
        before = self.outputs(inputs)
        if inputs["rst"]:
            self.__init__()
            return inputs, self.outputs(inputs), before
        if self.age is not None:
            self.age += 1
            if self.age in range(2, 32, 4):
                self.samples.append(inputs["miso"])
        write = (inputs["psel"] and inputs["penable"] and inputs["pwrite"]
                 and not before["pslverr"])
        if write and inputs["paddr"] == 0:
            self.age = self.done = 0
            self.byte = inputs["pwdata"] % 256
            self.samples = []
        if write and inputs["paddr"] == 12 and inputs["pwdata"] & 1:
            self.done = 0
        if self.age == 34:
            self.result = sum(bit << (7-i) for i, bit in enumerate(self.samples))
            self.done = 1
            self.age = None
        return inputs, self.outputs(inputs), before


class Peer:
    """Observe only CS, SCLK and MOSI. Launch the next MISO bit on falling edges."""

    def __init__(self, reply=0x3C, *, probe=False):
        self.reply = reply
        self.probe = probe
        self.received = []
        self.active = False
        self.bits = []
        self.clk = self.mosi = self.miso = 0

    def inputs(self):
        # Optional negative-control waveform: invert on the high half *after*
        # sampling, to distinguish rising-edge capture from falling-edge capture.
        return dict(miso=self.miso ^ int(self.probe and self.clk))

    def step(self, after):
        clk, mosi = after["sclk"], after["mosi"]
        if after["cs_n"]:
            if clk:
                raise ValueError("SCLK must idle low")
            if self.active:
                if len(self.bits) != 8 or self.clk:
                    raise ValueError("incomplete SPI frame")
                self.received.append(int("".join(map(str, self.bits)), 2))
            self.active = False
            self.miso = 0
        elif not self.active:
            if clk:
                raise ValueError("CS must fall before the first rising SCLK")
            self.active = True
            self.bits = []
            self.miso = self.reply >> 7
        elif self.clk and not clk:
            self.miso = (self.reply >> (7 - len(self.bits))) & 1 if len(self.bits) < 8 else 0
        elif mosi != self.mosi:
            raise ValueError("MOSI changed outside a falling edge")
        elif clk and not self.clk:
            if len(self.bits) == 8:
                raise ValueError("extra rising SCLK")
            self.bits.append(mosi)
        self.clk, self.mosi = clk, mosi


def suite():
    model = Model()
    peer = Peer()
    rows = []
    idle = dict.fromkeys(INPUTS, 0)

    def cycle(**pins):
        row = model.step(idle | peer.inputs() | pins)
        rows.append(row)
        peer.step(row[1])

    def access(addr, word=None, mask=15):
        for phase in (0, 1):
            cycle(psel=1, penable=phase, paddr=addr, pprot=5, pwrite=int(word is not None),
                  pwdata=word or 0, pstrb=mask if word is not None else 0)

    cycle(rst=1)
    access(0, 0xA6)
    access(4)
    access(0, 0xFF)  # Busy, no replacement.
    access(8)
    for _ in range(26):
        cycle()
    access(12, 1)  # W1C coincides with completion; completion wins.
    access(4)
    access(8)
    access(12, 0)
    access(0, 0xFFFFFFFF, mask=1)
    access(4, 0)
    access(0)
    access(12)
    access(4)

    peer.reply = 0x96
    peer.probe = True
    access(0, 0xFF00005B)
    access(8)  # Prior completed RX remains visible during the next transfer.
    for _ in range(32):
        cycle()
    access(8)
    access(12, 1)
    access(4)

    peer.probe = False
    access(0, 0xED)
    for _ in range(7):
        cycle()
    # A common reset cancels the in-flight byte at both ends.
    completed = peer.received
    peer = Peer()
    cycle(rst=1)
    access(4)
    access(8)
    access(0, 0x81)
    for _ in range(34):
        cycle()
    access(8)
    cycle()
    received = completed + peer.received
    if received != [0xA6, 0x5B, 0x81]:
        raise ValueError(f"wrong SPI frames {received}")
    errors = [i for i, (_, _, old) in enumerate(rows, 1) if old["pslverr"]]
    return rows, dict(transmitted=received, errors=errors, cancelled=1, clocks_per_bit=4)
