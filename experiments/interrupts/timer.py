"""RV32 memory-mapped machine timer and software interrupt sources."""
from ..mcu.basic import _Peripheral, transfer

WORD = (1 << 32) - 1
DOUBLE = (1 << 64) - 1


def replace_half(value, offset, data):
    shift = 8 * offset
    return (value & ~(WORD << shift)) | (data << shift)


class Mtime(_Peripheral):
    GRAPH = {"ApbMtime": {}}
    OUTPUTS = dict(_Peripheral.OUTPUTS, mtip=1)

    def __init__(self):
        self.mtime = 0
        self.mtimecmp = DOUBLE

    def signals(self):
        return dict(mtip=int(self.mtime >= self.mtimecmp))

    def registers(self, pins):
        return {0: self.mtime & WORD, 4: self.mtime >> 32,
                8: self.mtimecmp & WORD, 12: self.mtimecmp >> 32}

    def writable(self, addr, data, mask):
        return mask == 15 and addr in (0, 4, 8, 12)

    def tick(self, addr, data, mask):
        if addr in (0, 4):
            self.mtime = replace_half(self.mtime, addr, data)
        else:
            self.mtime = (self.mtime + 1) & DOUBLE
            if addr in (8, 12):
                self.mtimecmp = replace_half(self.mtimecmp, addr - 8, data)

    @staticmethod
    def exercises():
        # Reach the deadline exactly, then replace the low half.
        yield from transfer(8, 8)
        yield from transfer(12, 0)
        for _ in range(4):
            yield from transfer(0)
        yield from transfer(8, 100)
        yield from transfer(8)
        yield from transfer(12)

        # A low-word-first replacement with 1 would spuriously expire.
        # Protect the low half while moving the deadline into the next epoch.
        yield from transfer(8, WORD)
        yield from transfer(12, 1)
        yield from transfer(8, 1)
        yield from transfer(0, WORD-1)
        yield from transfer(0)
        yield from transfer(4)
        yield from transfer(0)
        yield from transfer(8)
        yield from transfer(12)

        # Unsigned comparison, then a full 64-bit wrap against all ones.
        yield from transfer(4, 0x80000000)
        yield from transfer(4)
        yield dict(rst=1)
        yield from transfer(4, WORD)
        yield from transfer(0, WORD-1)
        yield from transfer(0)
        yield from transfer(4)

        for addr in (0, 4, 8, 12):
            for mask in range(15):
                yield from transfer(addr, 0x12345678, mask)
                yield from transfer(addr)
            yield from transfer(addr, mask=1)
        yield from transfer(8, 0)
        yield from transfer(12, 0)
        setup, active = transfer(0, 100)
        yield setup
        yield active | dict(rst=1)
        for addr in (0, 4, 8, 12):
            yield from transfer(addr)


class Msip(_Peripheral):
    GRAPH = {"ApbMsip": {}}
    OUTPUTS = dict(_Peripheral.OUTPUTS, msip=1)

    def __init__(self):
        self.pending = 0

    def signals(self):
        return dict(msip=self.pending)

    def registers(self, pins):
        return {0: self.pending}

    def writable(self, addr, data, mask):
        return mask == 15 and addr == 0

    def tick(self, addr, data, mask):
        if addr == 0:
            self.pending = data & 1

    @staticmethod
    def exercises():
        for data in (1, 1, 0, 0x80000000, WORD, WORD-1, 1):
            yield from transfer(0, data)
            yield from transfer(0)
        for mask in range(15):
            yield from transfer(0, 0, mask)
            yield from transfer(0)
        yield dict(rst=1)
        setup, active = transfer(0, 1)
        yield setup
        yield active | dict(rst=1)
        yield from transfer(0)
