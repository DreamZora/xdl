"""R4c APB write-only I2C controller and an independently clocked pin observer."""
from collections import deque

INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4,
              pprot=3, scl_in=1, sda_in=1)
OUTPUTS = dict(pready=1, pslverr=1, prdata=32, scl_low=1, sda_low=1, i2c_irq=1)
GRAPH = {"ApbI2c": {}}
IDLE = dict.fromkeys(INPUTS, 0) | dict(scl_in=1, sda_in=1)
STOP = [(1, 1, "prepare"), (0, 1, "stop")]


class Model:
    """Schedule data directly as bit strings, without an RTL shift register."""

    def __init__(self):
        self.done = self.nack = 0
        self.wave = deque()
        self.payload = 0

    def outputs(self, inputs):
        scl, sda, _ = self.wave[0] if self.wave else (0, 0, "")
        access = inputs["psel"] and inputs["penable"]
        op = inputs["paddr"], inputs["pwrite"], inputs["pstrb"]
        status = (4, 0, 0)
        valid = op in (status, (12, 1, 15)) or (op == (0, 1, 15) and not self.wave)
        flags = 4 * bool(self.wave) + 2 * self.nack + self.done
        return dict(pready=1, pslverr=int(access and not valid),
                    prdata=flags if access and op == status else 0,
                    scl_low=scl, sda_low=sda, i2c_irq=self.done)

    def _send(self, data):
        self.done = self.nack = 0
        self.wave.extend([(0, 1, "start"), (1, 1, "hold")])
        for byte in (0x50 << 1, data & 255):
            for symbol in f"{byte:08b}A":
                low = int(symbol == "0")
                self.wave.extend([(1, low, "setup"), (0, low, symbol), (1, low, "hold")])
        self.wave.extend(STOP)

    def step(self, inputs):
        before = self.outputs(inputs)
        if inputs["rst"]:
            self.__init__()
        else:
            if (inputs["psel"] and inputs["penable"] and inputs["pwrite"]
                    and not before["pslverr"]):
                if inputs["paddr"] == 0:
                    self.wave.append((0, 0, "free"))
                    self.payload = inputs["pwdata"]
                elif inputs["pwdata"] & 1:
                    self.done = 0
            if self.wave:
                tag = self.wave[0][2]
                if tag == "free":
                    if inputs["scl_in"] and inputs["sda_in"]:
                        self.wave.popleft()
                        self._send(self.payload)
                    else:
                        self.done = self.nack = 0
                elif tag not in ("0", "1", "A", "stop") or inputs["scl_in"]:
                    self.wave.popleft()
                    if tag == "A" and inputs["sda_in"]:
                        self.nack = 1
                        self.wave = deque([(1, 0, "hold"), *STOP])
                    if tag == "stop":
                        self.done = 1
        return inputs, self.outputs(inputs), before


class Peer:
    """Resolve pull-ups, ACK and stretch requests from observed transitions only.

    'stretch' is keyed by rising edge within each transaction, including STOP.
    A byte is delivered to the target on STOP only after both acknowledgements.
    """

    def __init__(self, nack=None, stretch=None):
        self.nack = nack
        self.stretch = {4: 2, 9: 3, 19: 1} if stretch is None else stretch
        self.received = []
        self.scl = self.sda = 1
        self.starts = self.stops = self.stretched = 0
        self.active = self.pull = self.remaining = self.rises = 0
        self.end = self.rejected = False
        self.word = 0

    def inputs(self):
        return dict(scl_in=self.scl, sda_in=self.sda)

    def step(self, after):
        if after.get("scl_high") or after.get("sda_high"):
            raise ValueError("I2C cannot actively drive high")
        clk, data = after["scl_low"], after["sda_low"]
        if clk and self.scl and self.active:
            # Set ACK and stretching during SCL low. Keep the ACK until
            # the falling edge following the ninth rising edge.
            self.pull = int((self.rises == 8 and self.nack != "address")
                            or (self.rises == 17 and self.nack != "data"))
            self.remaining = self.stretch.get(self.rises + 1, 0)
        if self.remaining and not clk:
            self.remaining -= 1
            self.stretched += 1
            scl = 0
        else:
            scl = 1 - clk
        sda = int(not (data or self.pull))
        if self.active and not clk and self.rises in (8, 17) and data:
            raise ValueError("master must release SDA during ACK")
        if self.scl and scl and self.sda != sda:
            if not sda:
                if self.active:
                    raise ValueError("unexpected repeated START")
                self.starts += 1
                self.active = True
                self.end = self.rejected = False
                self.rises = self.word = 0
            else:
                if not self.active or not self.end:
                    raise ValueError("premature STOP")
                if not self.rejected:
                    self.received.append(self.word)
                self.active = False
                self.stops += 1
        if not self.scl and scl:
            if not self.active or self.end:
                raise ValueError("unexpected SCL rising edge")
            self.rises += 1
            if self.rejected or self.rises == 19:
                if sda:
                    raise ValueError("missing SDA low before STOP")
                self.end = True
            elif self.rises in (9, 18):
                self.rejected = bool(sda)
                if self.rises == 9:
                    if self.word != 0xA0:
                        raise ValueError(f"unexpected address byte {self.word:#x}")
                    self.word = 0
            else:
                self.word = self.word * 2 + sda
        self.scl, self.sda = scl, sda


def suite():
    """Use APB setup/access pairs and decode the two resolved wires independently."""
    rows, frames = [], []
    model = Model()
    peer = Peer()
    errors = 0

    def tick(**pins):
        row = model.step(IDLE | peer.inputs() | pins)
        rows.append(row)
        peer.step(row[1])

    def bus(addr, data=None, *, mask=None, error=0, value=0):
        nonlocal errors
        op = dict(psel=1, paddr=addr, pwdata=data or 0, pwrite=int(data is not None),
                  pstrb=int(data is not None) * 15 if mask is None else mask, pprot=7)
        tick(**op)
        tick(**op, penable=1)
        pre = rows[-1][2]
        if (pre["pslverr"], pre["prdata"]) != (error, value):
            raise ValueError(f"sample {len(rows)}: APB error={error} data={value}, got {pre}")
        errors += error

    tick(rst=1)
    bus(0, error=1)
    bus(4, 1, error=1)
    bus(4, mask=1, error=1)
    bus(8, error=1)
    bus(12, error=1)
    bus(0, 1, mask=1, error=1)
    bus(0x10, 1, error=1)

    for byte, nack, stretch, clocks in (
        (0xA5, None, None, 64), (0, "address", None, 36),
        (255, "data", {18: 11}, 69), (0x38, None, {}, 58),
    ):
        peer = Peer(nack, stretch)
        bus(0, 0x12340000 | byte)
        start = len(rows)
        bus(4, value=4)
        bus(0, 0x5A, error=1)  # must not overwrite a busy shifter
        for _ in range(clocks - 6):
            tick()
        bus(12, 1)  # completion must win over same-edge W1C
        if (len(rows) - start != clocks or rows[-1][2]["i2c_irq"]
                or not rows[-1][1]["i2c_irq"] or (peer.starts, peer.stops) != (1, 1)
                or peer.received != ([] if nack else [byte])):
            raise ValueError(f"sample {len(rows)}: incorrect I2C completion for {byte:#x}")
        flags = 3 if nack else 1
        bus(4, value=flags)
        bus(12, 0)
        bus(4, value=flags)
        frames.append(dict(byte=byte, nack=nack, clocks=clocks, stretched=peer.stretched,
                           received=peer.received, rises=peer.rises, status=flags))

    bus(12, 1)
    bus(4)
    bus(0, 0xAA)
    for _ in range(13):
        tick()
    if not peer.active:
        raise ValueError("reset missed active transaction")
    peer = Peer()
    tick(rst=1)
    bus(4)
    # A busy bus delays START without losing the accepted byte. Hold SCL,
    # then SDA (e.g. the peer is completing a STOP), then release both.
    select = dict(psel=1, pwrite=1, pstrb=15, pwdata=0x5D, scl_in=0)
    tick(**select)
    tick(**select, penable=1)
    for pins in (dict(scl_in=0), dict(scl_in=0, sda_in=0), dict(sda_in=0)):
        tick(**pins)
        if peer.starts:
            raise ValueError("START before bus free")
    tick()
    for _ in range(64):
        tick()
    bus(4, value=1)
    if peer.received != [0x5D]:
        raise ValueError("failed I2C recovery after reset")
    return rows, dict(frames=frames, errors=errors, after_reset=peer.received)
