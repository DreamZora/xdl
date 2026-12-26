"""APB UART oracle using absolute frame times and external wire samples."""
from collections import deque

INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3, rx=1)
OUTPUTS = dict(pready=1, pslverr=1, prdata=32, tx=1, uart_irq=1)
GRAPH = {"ApbUart": dict(sender="UartTx$DIV$4"), "UartTx$DIV$4": dict(queue="Fifo2$W$8"),
         "Fifo2$W$8": {}}


def frame(byte, stop=1):
    """8N1 waveform, LSB first, sampled four times per bit."""
    bits = (0, *((byte >> i) & 1 for i in range(8)), stop)
    return [v for v in bits for _ in range(4)]


def decode(rows):
    """Read post-edge TX alone, checking each bit's duration and stop level."""
    result, bits = [], []
    for n, (ins, after, _) in enumerate(rows, 1):
        pin = after["tx"]
        if ins["rst"]:
            if pin != 1:
                raise ValueError(f"sample {n}: TX low on reset")
            bits.clear()
        elif bits or pin != 1:
            if pin not in (0, 1) or (len(bits) % 4 and pin != bits[-1]):
                raise ValueError(f"sample {n}: TX changed inside bit")
            if len(bits) >= 36 and pin != 1:
                raise ValueError(f"sample {n}: missing TX stop")
            bits.append(pin)
            if len(bits) == 40:
                result.append(sum(bits[4 + 4*i] << i for i in range(8)))
                bits.clear()
    if bits:
        raise ValueError("truncated TX frame")
    return result


class Model:
    def __init__(self):
        self.time = self.available = 0
        self.reservations = deque()
        self.wire = deque()
        self.tx = 1
        self.history = deque([1, 1, 1], maxlen=3)
        self.start = None
        self.byte = None
        self.errors = 0

    def outputs(self, inputs):
        # Full FIFO can accept a write on the very edge that launches its head.
        ready = len(self.reservations) < 2 or self.reservations[0] == self.time + 1
        status = int(ready) | (int(self.byte is not None) << 1) | self.errors
        value = error = 0
        if inputs["psel"] and inputs["penable"]:
            addr, mask = inputs["paddr"], inputs["pstrb"]
            if inputs["pwrite"]:
                error = int(mask not in (1, 15) or not (addr == 12 or (addr == 0 and ready)))
            elif mask or addr not in (4, 8):
                error = 1
            else:
                value = status if addr == 8 else (self.byte or 0)
        return dict(pready=1, pslverr=error, prdata=value, tx=self.tx, uart_irq=int(status > 1))

    def _receive(self, rx):
        # At T+2 the receiver sees the pin from T. Validate at T+4, take
        # data samples from T+8 through T+36 and inspect stop at T+40.
        previous, pin, _ = self.history
        self.history.append(rx)
        if self.start is None:
            if previous and not pin:
                self.start = self.time
                self.bits = []
            return
        age = self.time - self.start
        if age == 2 and pin:
            self.start = None
        if age in range(6, 38, 4):
            self.bits.append(pin)
        if age == 38:
            self.start = None
            if not pin:
                self.errors |= 8
            elif self.byte is not None:
                self.errors |= 4
            else:
                self.byte = sum(x << i for i, x in enumerate(self.bits))

    def step(self, inputs):
        before = self.outputs(inputs)
        if inputs["rst"]:
            self.__init__()
        else:
            self.time += 1
            if inputs["psel"] and inputs["penable"] and not before["pslverr"]:
                if inputs["paddr"] == 0:
                    launch = max(self.time + 1, self.available)
                    self.reservations.append(launch)
                    self.available = launch + 40
                    self.wire.extend([1] * (launch - self.time - len(self.wire)))
                    self.wire.extend(frame(inputs["pwdata"] & 255))
                elif inputs["paddr"] == 4:
                    self.byte = None
                elif inputs["paddr"] == 12:
                    self.errors &= ~inputs["pwdata"]
            if self.reservations and self.reservations[0] == self.time:
                self.reservations.popleft()
            self.tx = self.wire.popleft() if self.wire else 1
            self._receive(inputs["rx"])
        return inputs, self.outputs(inputs), before


def suite():
    """Full FIFO, invalid accesses and simultaneous line and APB events."""
    uart = Model()
    idle = dict.fromkeys(INPUTS, 0) | {"rx": 1}
    rows, reads = [], []
    rejected = 0

    def tick(**pins):
        rows.append(uart.step(idle | pins))

    def bus(addr, data=None, *, mask=None, expect=0, error=0, rx=1):
        nonlocal rejected
        select = dict(psel=1, pwrite=int(data is not None), paddr=addr, pwdata=data or 0,
                      pstrb=(15 if data is not None else 0) if mask is None else mask, pprot=5)
        tick(**select, rx=rx)
        tick(**select, penable=1)
        pre = rows[-1][2]
        if (pre["pslverr"], pre["prdata"]) != (error, expect):
            raise ValueError(f"sample {len(rows)}: APB expected error={error}, "
                             f"data={expect}, got {pre}")
        rejected += error
        if addr == 4 and data is None and not error:
            reads.append(pre["prdata"])

    def line(bits):
        for bit in bits:
            tick(rx=bit)

    tick(rst=1)
    bus(8, expect=1)
    # Unselected access and invalid register directions must not launch TX.
    tick(penable=1, pwrite=1, pwdata=0x33, pstrb=1)
    for addr, value in ((0, None), (4, 42), (8, 42), (12, None), (1, 42), (16, 42)):
        bus(addr, value, error=1)
    for mask in range(16):
        if mask not in (1, 15):
            bus(0, 255, mask=mask, error=1)
    bus(4)
    bus(0, 0xFFFF0041, mask=1)
    launch = len(rows) + 1
    bus(0, 0x55)
    bus(0, 0xA3)
    bus(8)
    bus(0, 0xBE, error=1)
    # Put a fourth byte in the queue exactly when the first stop bit ends.
    while len(rows) < launch + 38:
        tick()
    bus(0, 0xFF)
    bus(8)
    line([1] * 124)

    line([0, 0] + [1] * 44)  # short low pulse fails the midpoint check
    bus(8, expect=1)
    line(frame(0x65) + frame(0x77)[:-1])
    bus(12, 4, mask=1)  # overflow wins over clear
    bus(8, expect=7)
    bus(4, mask=1, error=1)
    bus(4, expect=0x65)
    bus(8, expect=5)
    line(frame(0x23, stop=0)[:-1])
    bus(12, 8, rx=0)  # framing wins over clear, discard malformed byte
    bus(8, expect=13)
    bus(12, 12, mask=2, error=1)
    bus(8, expect=13)
    bus(12, 8)
    bus(8, expect=5)
    bus(12, 4)
    bus(8, expect=1)
    bus(4)
    # Simultaneous destructive read returns the first byte and retains the next.
    line(frame(0xA5) + frame(0x3C)[:-1])
    bus(4, expect=0xA5)
    bus(8, expect=3)
    bus(4, expect=0x3C)
    bus(8, expect=1)

    # Only the specified sample within each data bit holds the expected
    # value. A phase off by one decodes the complement.
    skew = frame(0x6C)
    for t in range(4, 36):
        skew[t] ^= int(t % 4 != 2)
    line(skew + [1])
    bus(4, expect=0x6C)
    bus(8, expect=1)

    bus(0, 0xC0)
    bus(0, 0xBB)
    line(frame(0xA3)[:19])
    tick(rst=1)
    bus(8, expect=1)
    bus(0, 0)
    line(frame(0) + [1, 1])
    bus(8, expect=3)
    bus(4)
    bus(8, expect=1)
    sent = decode(rows)
    if sent != [0x41, 0x55, 0xA3, 0xFF, 0]:
        raise ValueError(f"wrong TX frames: {sent}")
    return rows, dict(samples=len(rows), tx=sent, rx_reads=reads, rejected=rejected,
                      full_exchange=launch+40, resets=2)
