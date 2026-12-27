"""Clock the R6b reference directly, with no compiler, DUT or bus adapters."""
import unittest

from ..interrupts import local
from ..rv32.contract import BASE
from ..rv32.core import oracle
from .model import Core

QUIET = dict.fromkeys(local.INPUTS, 0)
BUS = ("req_valid", "fetch", "addr", "write_en", "size_code", "strb", "wdata", "rsp_ready")
NOP = 0x00000013
JUMP = 0x0080006F  # jal x0,+8


class Model(unittest.TestCase):
    def setUp(self):
        self.core = Core()
        self.edge(rst=1)

    def edge(self, **signals):
        pins = QUIET | signals
        expected = self.core.outputs(pins)
        inputs, post, pre = self.core.step(pins)
        self.assertEqual(inputs, pins)
        self.assertEqual(pre, expected)
        self.assertEqual(post.keys(), local.OUTPUTS.keys())
        self.assertEqual(post, self.core.outputs(pins))
        return post

    def fetch(self, word):
        self.assertEqual(self.edge(req_ready=1)["rsp_ready"], 1)
        return self.edge(rsp_valid=1, rdata=word)

    def enable(self):
        for word in (0x30445073, local.START):  # csrwi mie,8 then csrwi mstatus,8
            self.assertEqual(self.fetch(word)["csr_write"], 1)
            self.edge()

    def test_r2_programs_with_independent_stalls_and_commits(self):
        for case in oracle.cases():
            if case.name not in ("sum", "edges", "sum_wait", "edges_wait"):
                continue
            with self.subTest(case=case.name):
                memory = oracle.Memory(case)
                out = self.edge(rst=1)
                count = 0
                for _ in range(case.max_samples):
                    # A held offer has stable bus pins. The older instruction
                    # retires only on its first presentation.
                    inputs = memory.step({k: out[k] for k in BUS})
                    if out["retire"]:
                        expected = oracle.retirement(case.commits[count])
                        for key in expected.keys() - set(BUS):
                            self.assertEqual(out[key], expected[key], (count, key))
                        count += 1
                    out = self.edge(**inputs)
                    if count == len(case.commits):
                        break
                self.assertEqual(count, len(case.commits))
                memory.finish()

    def test_live_mip_read_changes_before_retire(self):
        self.assertEqual(self.fetch(local.READ)["rd_data"], 0)
        high = QUIET | dict(meip=1, mtip=1)
        self.assertEqual(self.core.outputs(high)["rd_data"], local.EXT | local.TIMER)
        self.assertEqual(self.core.outputs(QUIET)["rd_data"], 0)
        self.edge(msip=1)
        self.assertEqual(self.fetch(0x00130393)["rd_data"], local.SW+1)  # addi x7,x6,1

    def test_interrupted_prefetch_accept_or_drain_on_entry(self):
        for accepted in (0, 1):
            with self.subTest(accepted=accepted):
                self.edge(rst=1)
                self.enable()
                commit = self.fetch(JUMP)
                self.assertEqual((commit["addr"], commit["next_pc"]), (BASE+12, BASE+16))
                self.edge(req_ready=accepted)
                pins = QUIET | dict(msip=1, rsp_valid=accepted, rsp_error=1)
                _, out, before = self.core.step(pins)
                self.assertEqual((before["interrupt"], before["trap"], before["pc"]), (1, 1, BASE+16))
                self.assertEqual((before["req_valid"], before["rsp_ready"]), (1-accepted, accepted))
                self.assertEqual((out["mcause"], out["mepc"]), (0x80000003, BASE+16))
                if not accepted:
                    self.assertEqual(out["addr"], BASE+12)
                    self.edge(req_ready=1)
                    out = self.edge(rsp_valid=1, rsp_error=1)
                self.assertEqual((out["fetch"], out["addr"], out["trap"]), (1, BASE, 0))
                self.assertEqual(self.fetch(local.MRET)["next_pc"], BASE+16)
                self.assertEqual(self.edge(msip=1)["interrupt"], 1)

    def test_redirect_does_not_resample_interrupt(self):
        self.enable()
        self.fetch(JUMP)
        self.edge(req_ready=1)
        self.edge()  # Take the one boundary with all lines low.
        target = self.edge(msip=1, rsp_valid=1, rdata=local.STORE)
        self.assertEqual((target["addr"], target["fetch"], target["interrupt"]), (BASE+16, 1, 0))
        self.edge(msip=1, req_ready=1)
        self.assertEqual(self.edge(msip=1, rsp_valid=1, rdata=NOP)["retire"], 1)
        self.assertEqual(self.edge(msip=1)["interrupt"], 1)

    def test_fence_and_fresh_boundary_interrupt(self):
        self.enable()
        out = self.fetch(0x0000000F)
        self.assertEqual((out["retire"], out["req_valid"]), (1, 0))
        self.assertEqual(self.edge()["addr"], BASE+12)
        _, saved, entry = self.core.step(QUIET | dict(msip=1, req_ready=1))
        self.assertEqual((entry["interrupt"], entry["req_valid"], entry["pc"]), (1, 0, BASE+12))
        self.assertEqual((saved["mepc"], saved["addr"], saved["fetch"]), (BASE+12, BASE, 1))

    def test_stalled_fresh_fetch_and_data_fault(self):
        self.enable()
        self.edge()
        self.assertEqual(self.edge(msip=1)["req_valid"], 1)
        self.edge(req_ready=1, msip=1)
        req = self.edge(rsp_valid=1, rdata=local.LOAD, msip=1)
        self.assertEqual((req["addr"], req["strb"], req["wdata"]), (7, 8, 0))
        self.edge(req_ready=1)
        self.assertEqual(self.edge(rsp_error=1)["rsp_ready"], 1)
        fault = self.edge(rsp_error=1, rsp_valid=1, msip=1)
        self.assertEqual((fault["trap"], fault["interrupt"], fault["retire"]), (1, 0, 0))
        saved = self.edge(msip=1)
        self.assertEqual((saved["mcause"], saved["mtval"], saved["mepc"]), (5, 7, BASE+8))

    def test_rom_end_and_synchronous_reset(self):
        self.fetch(0x3FC0006F)  # jal x0,+1020
        self.edge(req_ready=1)
        self.assertEqual(self.edge(rsp_valid=1, rsp_error=1)["addr"], BASE+1020)
        last = self.fetch(NOP)
        self.assertEqual((last["retire"], last["req_valid"]), (1, 0))
        self.assertEqual(self.edge()["addr"], BASE+1024)
        self.edge(req_ready=1)
        reset = self.edge(rst=1, rsp_valid=1, rsp_error=1)
        self.assertEqual(reset, dict.fromkeys(local.OUTPUTS, 0) | local.RESET | oracle.request(BASE, fetch=1))

    def test_local_exception_and_failed_fetch(self):
        for word in (0xFFFFFFFF, 0x00301083):  # illegal and misaligned LH
            self.edge(rst=1)
            bubble = self.fetch(word)
            self.assertFalse(any(bubble[k] for k in (*BUS, "retire", "trap")))
            entry = self.edge()
            self.assertEqual((entry["trap"], entry["insn"]), (1, word))
            self.assertEqual(self.edge()["mcause"], 2 if word == 0xFFFFFFFF else 4)
        self.edge(req_ready=1)
        fault = self.edge(rsp_valid=1, rsp_error=1, rdata=NOP)
        self.assertEqual((fault["trap"], fault["insn"]), (1, 0))
        self.assertEqual(self.edge()["mcause"], 1)
