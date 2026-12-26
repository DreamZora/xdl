"""Check both reviewed images without a linker or the interrupt hardware model."""
from struct import pack_into, unpack_from
import unittest

from ..machine.core import Processor
from . import firmware


class ScriptedEvents(Processor):
    """Run one instruction at a time with scripted pending bits and claim data."""

    def __init__(self, base, polling, *, available=True, byte=0x5a, claims=(1, 2, 2)):
        self.base = base
        self.image = firmware.expected(base, polling=polling)
        self.available = available
        self.byte = byte
        self.claims = list(claims)
        self.pending = self.polls = 0
        self.entries = []
        self.completed = []
        self.memory = bytearray(1024)
        super().__init__(base)

    def _csr(self, word, src):
        index = word >> 20
        if index == 0x304:
            updates = {"mie": src} if word >> 12 & 7 == 1 else {}
            return self.state.get("mie", 0), updates, {}
        if index == 0x344:
            return self.pending, {}, {}
        return super()._csr(word, src)

    def _memory(self, load, addr, f3, value):
        yield from ()  # No bus wait cycles in this instruction-level test.
        if f3 != 2 or addr % 4:
            raise AssertionError("all device and RAM accesses must be full words")
        if firmware.EXIT <= addr < firmware.EXIT+1024 and not load:
            pack_into("<I", self.memory, addr-firmware.EXIT, value)
            return None, None
        offset = addr-self.base
        if load:
            if offset == 0x74:
                self.polls += 1
                return (3 if self.pending & 2048 else 0), None
            if offset == 0x78:
                return self.claims.pop(0), None
            return {4: self.byte, 0x7c: 0}[offset], None
        if offset == 0 and value == 0x41 and self.available:
            self.pending |= 2048
        elif offset == 0x78:
            self.completed.append(value)
            if not self.claims:
                self.pending &= ~2048
        elif offset == 0x90:
            self.pending = self.pending & ~8 | (value & 1) << 3
        elif offset == 0x88:
            self.pending = self.pending & ~128 | (128 if value == 128 else 0)
        return None, None

    def _run(self):
        regs = [0]*32
        pc = firmware.BASE
        for _ in range(400):
            eligible = self.pending & self.state.get("mie", 0)
            if self.state["mstatus"] & 8 and eligible:
                cause = next(i for i in (11, 3, 7) if eligible & (1 << i))
                self.entries.append((pc, cause))
                self.state.update(mepc=pc, mcause=0x80000000 | cause, mstatus=0x1880)
                pc = self.state["mtvec"]
            word, = unpack_from("<I", self.image, pc-firmware.BASE)
            pc, write, _, updates, _ = yield from self._execute(pc, word, regs)
            if write:
                regs[write[0]] = write[1]
            self.state.update(updates)
            if pc == firmware.STOP:
                yield {}
                return
        raise AssertionError("firmware failed to exit within budget")


class DevicesFirmware(unittest.TestCase):
    def test_same_signature_poll_and_interrupt(self):
        for base in (0x1000, 0x2000):
            for polling in (False, True):
                with self.subTest(base=base, polling=polling):
                    cpu = ScriptedEvents(base, polling)
                    self.assertEqual(cpu.memory, firmware.ram())
                    self.assertEqual(cpu.completed, [1, 2, 2])
                    expected = [(firmware.RESUME, code) for code in (11, 11, 11, 3, 7)]
                    self.assertEqual(cpu.entries, [] if polling else expected)
                    self.assertEqual(cpu.pending, 0)

    def test_bad_claim_missing_source_and_bad_byte(self):
        for polling in (False, True):
            timeout = ScriptedEvents(0x1000, polling, available=False)
            self.assertEqual((timeout.memory[0], timeout.polls), (2, 16))
            for bad in (dict(claims=(2, 1, 2)), dict(byte=0x55), dict(claims=(1, 2))):
                with self.subTest(polling=polling, bad=bad):
                    cpu = ScriptedEvents(0x2000, polling, **bad)
                    self.assertEqual(cpu.memory[0], 3)

    def test_image_checks(self):
        for polling in (False, True):
            image = firmware.expected(polling=polling)
            moved = firmware.expected(0x2000, polling=polling)
            self.assertEqual(image[4:], moved[4:])
            with self.assertRaisesRegex(ValueError, "0x80000000"):
                firmware.verify(image, moved)
            with self.assertRaisesRegex(ValueError, "length"):
                firmware.verify(image[:-4], image)
        with self.assertRaisesRegex(ValueError, "IO base"):
            firmware.expected(0x3000)
        with self.assertRaisesRegex(ValueError, "0x80000200"):
            firmware.verify(image[:512] + b"\0"*4 + image[516:], image)
