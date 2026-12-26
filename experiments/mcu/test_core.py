"""Check the reactive MCU processor against independently fixed bus schedules."""
import unittest

from ..axi_lite import cpu
from ..rv32.contract import BASE
from .core import Processor


class ProcessorTests(unittest.TestCase):
    def test_r4a_programs_on_both_edges(self):
        model = Processor()
        count = 0
        for program, start, rows, _ in cpu._plans():
            for n, (inputs, after, before) in enumerate(rows, start):
                with self.subTest(case=program.name, sample=n):
                    self.assertEqual(model.outputs(), before)
                    model.step(inputs)
                    self.assertEqual(model.outputs(), after)
                count += 1
        self.assertEqual(count, 563)

    def tick(self, **inputs):
        self.model.step(cpu.QUIET | inputs)
        return self.model.outputs()

    def issue(self, pc, insn):
        self.assertEqual(self.tick(), cpu.IDLE | dict(arvalid=1, arprot=4, araddr=pc))
        self.assertEqual(self.tick(arready=1), cpu.IDLE | dict(rready=1))
        self.assertEqual(self.tick(rvalid=1, rdata=insn), cpu.IDLE)
        self.assertEqual(self.tick(), cpu.IDLE)
        return self.tick()

    def test_moved_clear_word_and_live_read_lanes(self):
        for page in (1, 2):
            with self.subTest(page=page):
                self.model = Processor(io_base=0x2000)
                first = self.issue(BASE, page << 12 | 0x2B7)  # lui x5,page
                self.assertEqual(first["rd_data"], page << 12)
                self.tick()
                self.assertEqual(self.issue(BASE + 4, 0x00528303), cpu.IDLE)  # lb x6,5(x5)
                if page == 2:
                    self.assertEqual(self.tick(), cpu.IDLE)
                    self.assertEqual(self.tick(), cpu.IDLE | dict(pc=BASE+4, insn=0x00528303, fault=5))
                else:
                    self.assertEqual(self.tick(), cpu.IDLE | dict(arvalid=1, araddr=0x1004))
                    self.tick(arready=1)
                    loaded = self.tick(rvalid=1, rdata=0xAAAA80FF)
                    self.assertEqual(loaded["rd_data"], 0xFFFFFF80)
                    self.assertEqual((loaded["rmask"], loaded["mem_data"]), (2, 0x8000))

    def test_fetched_code_and_reset(self):
        self.model = Processor()
        self.assertEqual(self.issue(BASE, 0x008000EF)["next_pc"], BASE + 8)  # jal x1,+8
        self.tick()
        self.assertEqual(self.issue(BASE+8, 0xFC00F113)["rd_data"], BASE)  # andi x2,x1,-64
        self.tick()
        self.tick()
        self.tick(arready=1)
        self.assertEqual(self.tick(rst=1, rvalid=1, rdata=0xFFFFFFFF), cpu.IDLE)
        self.assertEqual(self.issue(BASE, 0x00108113)["rd_data"], 1)  # addi x2,x1,1

    def test_reject_unknown_fetched_instruction(self):
        self.model = Processor()
        with self.assertRaisesRegex(ValueError, "unsupported instruction 0xffffffff at 0x80000000"):
            self.issue(BASE, 0xFFFFFFFF)
