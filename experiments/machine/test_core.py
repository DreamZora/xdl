"""Check trap timing against fixed AXI transactions and short hand-encoded programs."""
import unittest

from ..axi_lite import cpu
from ..mcu import firmware, system
from ..rv32.contract import BASE
from .core import Processor


def csr(number, op, source=0, rd=0):
    return number << 20 | source << 15 | op << 12 | rd << 7 | 0x73


class ProcessorTests(unittest.TestCase):
    def setUp(self):
        self.chip = Processor()

    def tick(self, **pins):
        self.chip.step(cpu.QUIET | pins)
        return self.chip.outputs()

    def issue(self, pc, insn):
        ar = self.tick()
        self.assertEqual((ar["arvalid"], ar["arprot"], ar["araddr"]), (1, 4, pc))
        self.assertEqual(self.tick(arready=1)["rready"], 1)
        self.tick(rvalid=1, rdata=insn)
        self.tick()
        out = self.tick()
        self.assertEqual((out["pc"], out["insn"]), (pc, insn))
        return out

    def test_r4a_schedules_through_error_response(self):
        # Includes split writes, stalls, a narrow read rejected before AR,
        # fetch DECERR, and SLVERR/DECERR on both loads and stores.
        for program in cpu.programs():
            with self.subTest(case=program.name):
                self.tick(rst=1)
                for inputs, expected in cpu.Schedule(program).pins:
                    observed = self.chip.outputs()
                    if expected["fault"]:
                        self.assertEqual(observed["trap"], 1)
                        self.assertEqual({k: observed[k] for k in cpu.OUTPUTS},
                                         dict(expected, fault=0))
                        result = self.tick()
                        op, addr, *_ = program.failed
                        self.assertEqual(result["mcause"], {"F": 1, "R": 5, "W": 7}[op])
                        self.assertEqual((result["mepc"], result["mtval"]), (expected["pc"], addr))
                        self.assertEqual(self.tick()["araddr"], BASE)
                        break
                    self.assertEqual(observed["trap"], 0)
                    self.assertEqual({k: observed[k] for k in cpu.OUTPUTS}, expected)
                    self.chip.step(inputs)
                else:
                    self.assertIsNone(program.failed)

    def test_expanded_firmware_preserves_every_r4c_bus_cycle(self):
        for profile, base in (("full", 0x1000), ("moved", 0x2000)):
            model = Processor(base)
            rows = system.trace(profile, firmware.expected(True, base))
            for n, (inputs, after, before) in enumerate(rows, 1):
                model.step(system.port("m0_", before) | {"rst": inputs["rst"]})
                observed = model.outputs()
                self.assertEqual((observed["trap"], observed["mstatus"]), (0, 0x1800))
                expected = after | system.port("m0_", after)
                self.assertEqual({k: observed[k] for k in cpu.OUTPUTS},
                                 {k: expected[k] for k in cpu.OUTPUTS}, (profile, n))

    def test_pre_access_traps_and_illegal_words(self):
        for insn, cause, value in (
            (0x002000EF, 0, BASE+2),   # jal x1,+2
            (0x003000E7, 0, 2),        # jalr x1,3(x0)
            (0x00000163, 0, BASE+2),   # beq x0,x0,+2
            (0x00101083, 4, 1),        # lh x1,1(x0)
            (0x00002123, 6, 2),        # sw x0,2(x0)
            (0x00100073, 3, BASE),     # ebreak
            (0x00000073, 11, 0),       # ecall
            (0xFFFFFFFF, 2, 0xFFFFFFFF),
            (0x302000F3, 2, 0x302000F3),  # MRET with nonzero rd
            (0x02001093, 2, 0x02001093),  # invalid SLLI
        ):
            with self.subTest(insn=hex(insn)):
                self.tick(rst=1)
                event = self.issue(BASE, insn)
                self.assertEqual((event["trap"], event["retire"], event["rd_we"]), (1, 0, 0))
                self.assertEqual((event["mepc"], event["mcause"], event["mtval"]), (0, 0, 0))
                after = self.tick()
                self.assertEqual((after["mepc"], after["mcause"], after["mtval"]), (BASE, cause, value))
        # Same misaligned target, but an untaken branch must still retire.
        branch = self.issue(BASE, 0x00001163)
        self.assertEqual((branch["retire"], branch["next_pc"]), (1, BASE+4))

    def test_six_csr_operations_and_suppression(self):
        self.issue(BASE, 0x00B00093)  # addi x1,x0,11
        self.tick()
        for i, (op, source, rd, read, write, old, new) in enumerate((
            (1, 1, 0, 0, 1, 0, 11), (2, 0, 2, 1, 0, 11, 11),
            (3, 1, 2, 1, 1, 11, 0), (5, 7, 2, 1, 1, 0, 7),
            (6, 8, 0, 1, 1, 7, 15), (7, 5, 2, 1, 1, 15, 10),
            (2, 3, 2, 1, 1, 10, 10),  # x3 is zero, but rs1 is not x0.
            (5, 0, 0, 0, 1, 10, 0), (7, 0, 0, 1, 0, 0, 0),
        ), 1):
            event = self.issue(BASE+4*i, csr(0x340, op, source, rd))
            self.assertEqual((event["csr_read"], event["csr_write"], event["retire"]), (read, write, 1))
            self.assertEqual((event["rd"], event["rd_data"]), (rd, old if rd else 0))
            self.assertEqual((event["mscratch"], self.tick()["mscratch"]), (old, new))

    def test_read_only_csr_and_unknown_number(self):
        for op in (2, 3, 6, 7):
            self.tick(rst=1)
            event = self.issue(BASE, csr(0xF14, op, 0, 1))
            self.assertEqual((event["csr_read"], event["csr_write"], event["rd_data"]), (1, 0, 0))
        for insn in (csr(0xF14, 1), csr(0xF14, 2, 1), csr(0xF14, 5), csr(0xF14, 7, 1),
                     csr(0x340, 4), csr(0x304, 2, 0, 1)):
            self.tick(rst=1)
            event = self.issue(BASE, insn)
            self.assertEqual((event["trap"], event["csr_read"], event["csr_write"]), (1, 0, 0))
            after = self.tick()
            self.assertEqual((after["mcause"], after["mtval"]), (2, insn))

    def test_handler_adjusts_mepc_and_mret_restores_status(self):
        self.issue(BASE, csr(0x305, 5, 19))
        self.assertEqual(self.tick()["mtvec"], 16)
        self.issue(BASE+4, csr(0x300, 5, 31))
        self.assertEqual(self.tick()["mstatus"], 0x1808)
        self.assertEqual(self.issue(BASE+8, 0x73)["trap"], 1)
        after = self.tick()
        self.assertEqual((after["mepc"], after["mstatus"]), (BASE+8, 0x1880))
        self.assertEqual(self.issue(16, csr(0x341, 2, 0, 1))["rd_data"], BASE+8)
        self.tick()
        self.issue(20, 0x00708093)  # addi x1,x1,7
        self.tick()
        self.issue(24, csr(0x341, 1, 1))
        self.assertEqual(self.tick()["mepc"], BASE+12)
        ret = self.issue(28, 0x30200073)
        self.assertEqual((ret["retire"], ret["next_pc"], ret["mstatus"]), (1, BASE+12, 0x1880))
        self.assertEqual(self.tick()["mstatus"], 0x1888)
        self.assertEqual(self.issue(BASE+12, 0x00000117)["rd_data"], BASE+12)  # auipc x2,0

    def test_reset_discards_pending_commit_trap_or_error(self):
        for insn in (csr(0x340, 5, 31), 0x00100073):
            self.issue(BASE, insn)
            self.assertEqual(self.tick(rst=1), Processor().outputs())
        self.tick()
        self.tick(arready=1)
        self.assertEqual(self.tick(rvalid=1, rresp=3, rst=1), Processor().outputs())
