"""Check the frozen programs against scripted RAM/IRQ effects, without Xumi or AXI."""
from hashlib import sha256
from struct import pack_into, unpack_from
import unittest

from ...interrupts.core import Processor
from .. import firmware as fw


class Scripted(Processor):
    """Schedule completion in fetches, independent of any DMA or bridge timing."""

    def __init__(self, profile, *, corrupt=None, sticky=False, inject=None):
        self.rom = fw.image(profile)
        self.ram = bytearray(fw.data())
        self.corrupt = corrupt
        self.sticky = sticky
        self.inject = profile == "retry" if inject is None else inject
        self.config = []
        self.commands = []
        self.returns = []
        self.status = self.delay = 0
        super().__init__()
        for _ in range(5000):
            self.step({"rst": 0})
            pins = self.outputs()
            if pins["retire"] and pins["insn"] == 0x30200073:
                self.returns.append(pins["next_pc"])
            if pins["retire"] and pins["pc"] == fw.FINISH:
                if (pins["mem_addr"], pins["wmask"], pins["next_pc"]) != (fw.EXIT, 15, fw.STOP):
                    raise AssertionError("bad exit store")
                self.result = pins["mem_data"]
                return
        raise AssertionError("no exit store within the scripted run")

    def _complete(self):
        if self.config != [(0, fw.SRC), (4, fw.DST), (8, 253)]:
            raise AssertionError(f"bad DMA programming sequence {self.config}")
        error = self.inject and self.commands == [1]
        length = 16 if error else 253
        self.ram[0x200:0x200+length] = self.ram[0x40:0x40+length]
        if self.corrupt is not None:
            self.ram[self.corrupt] ^= 1
        self.status = 4 if error else 2
        self.pending = 0x800

    def _transfer(self, op, addr, mask=15, data=0):
        if mask != 15 or addr % 4:
            raise AssertionError("expected aligned full-word accesses")
        if op == "F" and self.delay:
            self.delay -= 1
            if not self.delay:
                self._complete()
        yield {}
        if op == "F":
            return 0, unpack_from("<I", self.rom, addr-fw.BASE)[0]
        if fw.DATA <= addr <= fw.EXIT:
            if self.status and addr not in (fw.SCRATCH, fw.EXIT):
                raise AssertionError("RAM readback before completion and acknowledgement")
            if op == "W":
                pack_into("<I", self.ram, addr-fw.DATA, data)
            return 0, unpack_from("<I", self.ram, addr-fw.DATA)[0]
        if addr != fw.CONTROL+12:
            self.config.append((addr-fw.CONTROL, data))
        elif op == "R":
            return 0, self.status
        else:
            self.commands.append(data)
            if data == 1 and self.status == 0:
                # In race, the IRQ falls between the second scratch load and store.
                self.status, self.delay = 1, 8
            elif data == 2 and self.status in (2, 4):
                self.status = 0
                self.pending = 0x800 if self.sticky else 0
            else:
                raise AssertionError(f"command {data} at status {self.status}")
        return 0, 0


class TestFirmware(unittest.TestCase):
    def test_distinct_source_and_all_destination_bytes_change(self):
        initial = fw.data()
        src, dst = initial[0x40:0x140], initial[0x200:0x300]
        self.assertEqual(len(initial), 1024)
        self.assertEqual(sha256(initial).hexdigest(),
                         "81dba1b769058539020b3658275ff774c2dc32253642d7673d126047b1c7b44a")
        self.assertEqual(len(set(src)), 256)
        self.assertTrue(all(a != b for a, b in zip(src, dst)))

    def test_real_mret_restores_interrupted_loop_and_counts_services(self):
        for profile in fw.PROFILES:
            with self.subTest(profile=profile):
                cpu = Scripted(profile)
                self.assertEqual(cpu.result, 1)
                errors = int(profile == "retry")
                self.assertEqual(cpu.commands, [1, 2] * (1+errors))
                self.assertEqual(cpu.returns, [fw.BASE + 0x5c] * (1+errors))
                self.assertEqual(cpu.state["mstatus"], 0x1888)
                self.assertEqual(cpu.pending, 0)
                want = bytearray(fw.data())
                want[0x200:0x2fd] = want[0x40:0x13d]
                pack_into("<4I", want, 0x3f0, 1+errors, errors, 2 if profile == "race" else 0, 1)
                self.assertEqual(cpu.ram, want)

    def test_corruption_and_invalid_service_do_not_signal_success(self):
        for offset, code in ((0x78, 4), (0x2f8, 4), (0x13f, 5), (0x2fc, 5), (0x2ff, 5),
                             (0x3c, 6), (0x140, 6), (0x1fc, 6), (0x300, 6)):
            with self.subTest(offset=hex(offset)):
                self.assertEqual(Scripted("quiet", corrupt=offset).result, code)
        self.assertEqual(Scripted("quiet", sticky=True).result, 7)
        self.assertEqual(Scripted("quiet", inject=True).result, 7)
        self.assertEqual(Scripted("retry", inject=False).result, 7)

    def test_frozen_rom_rejects_bad_lengths_and_changed_instructions(self):
        with self.assertRaisesRegex(ValueError, "unknown DMA"):
            fw.image("other")
        for profile in fw.PROFILES:
            rom = fw.image(profile)
            size = 632 if profile == "retry" else 604
            self.assertEqual(len(rom), 1024)
            self.assertEqual(fw._verify(profile, rom[:size]), rom)
            for bad in (rom[:size-4], rom + b"\0"*4):
                with self.assertRaisesRegex(ValueError, "text needs"):
                    fw._verify(profile, bad)
            with self.assertRaisesRegex(ValueError, "PC 0x80000180"):
                fw._verify(profile, rom[:0x180] + bytes(4) + rom[0x184:size])
