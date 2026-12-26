"""APB watchdog oracle using absolute expiration deadlines."""
INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3)
OUTPUTS = dict(pready=1, pslverr=1, prdata=32, wd_reset=1, wd_cause=1)
GRAPH = {"ApbWatchdog": {}}
IDLE = dict.fromkeys(INPUTS, 0)


class Model:
    def __init__(self):
        self.now = self.period = self.cause = self.pulse = 0
        self.deadline = None

    def outputs(self, inputs):
        value = error = 0
        if inputs["psel"] and inputs["penable"]:
            addr, data, mask = inputs["paddr"], inputs["pwdata"], inputs["pstrb"]
            if inputs["pwrite"]:
                valid = {0: data <= 0xffff, 4: self.deadline is not None and data == 0x5a,
                         12: data in (0, 1)}
                error = int(mask != 15 or not valid.get(addr))
            elif mask or addr not in (0, 8, 12):
                error = 1
            else:
                left = 0 if self.deadline is None else self.deadline - self.now
                value = {0: self.period, 8: left, 12: self.cause}[addr]
        return dict(pready=1, pslverr=error, prdata=value, wd_reset=self.pulse,
                    wd_cause=self.cause)

    def step(self, inputs):
        before = self.outputs(inputs)
        if inputs["rst"]:
            self.__init__()
        else:
            self.now += 1
            self.pulse = 0
            if (inputs["psel"] and inputs["penable"] and inputs["pwrite"]
                    and not before["pslverr"]):
                addr, data = inputs["paddr"], inputs["pwdata"]
                if addr == 12:
                    self.cause &= ~data
                else:
                    if addr == 0:
                        self.period = data
                    self.deadline = self.now + self.period if self.period else None
            if self.deadline == self.now:
                self.period = 0
                self.deadline = None
                self.cause = self.pulse = 1
        return inputs, self.outputs(inputs), before


def suite():
    model = Model()
    rows = []

    def tick(**pins):
        rows.append(model.step(IDLE | pins))

    def access(addr, data=None, mask=None):
        write = data is not None
        if mask is None:
            mask = 15 if write else 0
        request = dict(psel=1, pwrite=int(write), paddr=addr, pwdata=data or 0,
                       pstrb=mask, pprot=len(rows) % 8)
        tick(**request)
        tick(**request, penable=1)

    tick(rst=1)
    access(4, 0x5a)  # Disarmed.
    access(0, 2)
    access(4, 0x5a)  # Feed, reprogram and disable on the last possible edge.
    access(0, 2)
    access(0, 0)
    tick()
    access(8)

    access(0, 2)
    access(4, 0xa5)  # Bad key does not postpone the deadline.
    access(12)
    access(0)
    access(8)
    access(12, 0)
    access(12)
    access(12, 1)
    access(12)
    access(0, 2)
    access(12, 1)  # New timeout takes priority over a simultaneous W1C.
    tick()
    access(12)
    access(0, 1)
    tick()
    tick(rst=1)
    access(12)

    # An invalid transfer or an unselected access must leave the deadline alone.
    access(0, 0xffff)
    tick(penable=1, pwrite=1, pstrb=15)
    access(0, 65536)
    access(0, 0, 3)
    access(4, 0x5a, 1)
    access(4)
    access(8, 0)
    access(12, 2)
    access(12, mask=15)
    access(1)
    access(16, 0)
    access(0)
    access(8)
    access(0, 1)
    tick(rst=1)  # Power reset overrides expiry.
    access(8)

    # The firmware sequence uses a 256-tick deadline.
    access(0, 256)
    for _ in range(254):
        tick()
    access(4, 0x5a)
    access(8)
    access(0, 0)
    for _ in range(256):
        tick()
    access(0)
    access(12)
    pulses = [n for n, (_, after, _) in enumerate(rows, 1) if after["wd_reset"]]
    errors = [n for n, (_, _, old) in enumerate(rows, 1) if old["pslverr"]]
    return rows, dict(pulses=pulses, errors=errors,
                      accesses=sum(p["psel"] & p["penable"] for p, _, _ in rows))
