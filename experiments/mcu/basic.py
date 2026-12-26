"""Byte-addressed APB scoreboards and host traffic for GPIO, PWM and timer."""


def transfer(addr, data=None, mask=None):
    """One setup edge followed by one zero-wait access edge."""
    if mask is None:
        mask = 15 if data is not None else 0
    setup = dict(psel=1, paddr=addr, pwrite=int(data is not None),
                 pwdata=data or 0, pstrb=mask)
    yield setup
    yield dict(setup, penable=1)


class _Peripheral:
    INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3)
    OUTPUTS = dict(pready=1, pslverr=1, prdata=32)

    def outputs(self, inputs):
        pins = dict(pready=1, pslverr=0, prdata=0)
        if inputs["psel"] and inputs["penable"]:
            addr = inputs["paddr"]
            if inputs["pwrite"]:
                valid = self.writable(addr, inputs["pwdata"], inputs["pstrb"])
            else:
                registers = self.registers(inputs)
                valid = inputs["pstrb"] == 0 and addr in registers
                if valid:
                    pins["prdata"] = registers[addr]
            pins["pslverr"] = int(not valid)
        return pins | self.signals()

    def step(self, inputs):
        before = self.outputs(inputs)
        if inputs["rst"]:
            self.__init__()
        else:
            write = (inputs["psel"] and inputs["penable"] and inputs["pwrite"]
                     and not before["pslverr"])
            self.tick(inputs["paddr"] if write else None, inputs["pwdata"], inputs["pstrb"])
        return inputs, self.outputs(inputs), before

    @classmethod
    def suite(cls):
        unit = cls()
        rows = []
        for i, changes in enumerate(cls.stimulus()):
            pins = dict.fromkeys(cls.INPUTS, 0)
            pins.update(pprot=(i // 2) % 8)
            if "gpio_in" in pins:
                pins["gpio_in"] = 0xCAFE0010 ^ (i * 0x10101)
            rows.append(unit.step(pins | changes))
        accepted = [p for p, _, old in rows if p["psel"] and p["penable"]
                    and not p["rst"] and not old["pslverr"]]
        return rows, dict(reads=sum(1 - p["pwrite"] for p in accepted),
                          writes=sum(p["pwrite"] for p in accepted),
                          errors=sum(old["pslverr"] for _, _, old in rows),
                          resets=sum(p["rst"] for p, _, _ in rows))

    @classmethod
    def stimulus(cls):
        yield dict(rst=1)
        # A non-selected slave can see PENABLE during another slave's access.
        yield dict(penable=1, pwrite=1, pwdata=1, pstrb=15)
        yield from cls.exercises()
        for offset in (*range(16), 16, 0x1000, 0x10004, 0xFFFFFFFC):
            yield from transfer(offset)
            yield from transfer(offset, 1)
        for mask in range(1, 16):
            yield from transfer(0, mask=mask)
        yield from transfer(0)
        yield from transfer(4)
        yield dict(rst=1)
        yield {}


class Gpio(_Peripheral):
    GRAPH = {"ApbGpio": {}}
    INPUTS = dict(_Peripheral.INPUTS, gpio_in=32)
    OUTPUTS = dict(_Peripheral.OUTPUTS, gpio_out=32)

    def __init__(self):
        self.data = bytearray(4)

    def signals(self):
        return dict(gpio_out=int.from_bytes(self.data, "little"))

    def registers(self, pins):
        return {0: int.from_bytes(self.data, "little"), 4: pins["gpio_in"]}

    def writable(self, addr, data, mask):
        return addr == 0

    def tick(self, addr, data, mask):
        if addr == 0:
            for i, byte in enumerate(data.to_bytes(4, "little")):
                if mask & (1 << i):
                    self.data[i] = byte

    @staticmethod
    def exercises():
        yield from transfer(0, 0xCAFEBABE)
        for mask in range(16):
            yield from transfer(0, 0x12345678 ^ (mask * 0x11111111), mask)
            yield from transfer(0)
            yield from transfer(4)


class Pwm(_Peripheral):
    GRAPH = {"ApbPwm": {}}
    OUTPUTS = dict(_Peripheral.OUTPUTS, pwm=1)

    def __init__(self):
        self.enabled = self.duty = self.phase = 0

    def signals(self):
        return dict(pwm=int(self.enabled and self.phase < self.duty))

    def registers(self, pins):
        return {0: self.enabled, 4: self.duty, 8: self.phase}

    def writable(self, addr, data, mask):
        return mask == 15 and ((addr == 0 and data <= 1) or (addr == 4 and data <= 8))

    def tick(self, addr, data, mask):
        if self.enabled:
            self.phase = (self.phase + 1) % 8
        if addr == 0:
            self.enabled = data
            if not data:
                self.phase = 0
        if addr == 4:
            self.duty = data

    @staticmethod
    def exercises():
        for duty in range(9):
            yield from transfer(4, duty)
            yield from transfer(0, 1)
            for _ in range(8):
                yield from transfer(8)
            yield from transfer(0, 0)
        yield from transfer(0, 1)
        yield from transfer(4, 2)
        for mask in range(15):
            yield from transfer(4, 7, mask)
        for addr, data in ((0, 2), (4, 9), (4, 0x10000005)):
            yield from transfer(addr, data)
            yield from transfer(addr)


class Timer(_Peripheral):
    GRAPH = {"ApbTimer": {}}
    OUTPUTS = dict(_Peripheral.OUTPUTS, timer_irq=1)

    def __init__(self):
        self.enabled = self.count = self.done = 0
        self.period = 16

    def signals(self):
        return dict(timer_irq=self.done)

    def registers(self, pins):
        return {0: self.enabled, 4: self.period, 8: self.count, 12: self.done}

    def writable(self, addr, data, mask):
        return mask == 15 and ((addr in (0, 12) and data <= 1)
                               or (addr == 4 and 1 <= data <= 65535))

    def tick(self, addr, data, mask):
        # Finish the previous interval even on a simultaneous reprogramming edge.
        if self.enabled:
            self.count += 1
        if addr == 12 and data == 1:
            self.done = 0
        if self.count == self.period:
            self.count = 0
            self.done = 1
        if addr == 0:
            self.enabled = data
            if not data:
                self.count = 0
        if addr == 4:
            self.period = data
            self.count = 0

    @staticmethod
    def exercises():
        yield from transfer(4)
        yield from transfer(4, 2)
        yield from transfer(0, 1)
        yield from transfer(12, 1)  # First expiry on the W1C edge.
        yield from transfer(12)
        yield from transfer(0, 0)
        yield from transfer(12, 0)
        yield from transfer(12, 1)
        yield from transfer(4, 1)
        yield from transfer(0, 1)
        yield from transfer(12, 1)
        yield from transfer(4, 65535)
        yield from transfer(12, 1)
        yield from transfer(8)
        for mask in range(15):
            yield from transfer(4, 1, mask)
        for addr, data in ((0, 2), (12, 2), (4, 0), (4, 65536), (4, 0xFFFF0008)):
            yield from transfer(addr, data)
            yield from transfer(addr)
        yield from transfer(4, 5)
        for _ in range(7):
            yield from transfer(8)
