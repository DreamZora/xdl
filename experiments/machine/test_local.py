"""Check the timing coverage and cancellation points of the local-port vectors."""
import unittest

from ..rv32.contract import BASE
from . import local


class LocalPort(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows, spans = local.suite()
        cls.cases = {k: rows[v["first"]-1:v["last"]] for k, v in spans.items()}

    def test_stalls_and_poisoned_bus_before_completion(self):
        for name in ("fetch", "load", "store", "success"):
            with self.subTest(name=name):
                cases = self.cases[name]
                waiting = [p for ins, _, p in cases[1:] if p["req_valid"] and not ins["req_ready"]]
                self.assertEqual(len(waiting), 2)
                self.assertEqual(waiting[0], waiting[1])
                delayed = [(ins, p) for ins, _, p in cases[1:] if p["rsp_ready"] and not ins["rsp_valid"]]
                self.assertEqual([i["rsp_error"] for i, _ in delayed], [1, 0, 1])
                for ins, after, pre in cases[1:]:
                    if ((pre["req_valid"] and not ins["req_ready"]) or
                            (pre["rsp_ready"] and not ins["rsp_valid"])):
                        self.assertEqual(after, pre)
        success = self.cases["success"]
        self.assertFalse(any(after["trap"] for _, after, _ in success))
        wb = success[-1][2]
        self.assertEqual((wb["rd_data"], wb["mem_addr"], wb["rmask"]), (0xE7, 7, 8))

    def test_fault_entry_and_first_commit_after_mret(self):
        for name, cause, value in (("fetch", 1, BASE+12), ("load", 5, 7), ("store", 7, 6)):
            with self.subTest(name=name):
                rows = self.cases[name]
                entry, = [(p, after) for _, after, p in rows[1:] if p["trap"]]
                old, new = entry
                self.assertEqual((old["pc"], old["retire"], old["mstatus"]), (BASE+12, 0, 0x1808))
                self.assertEqual((new["mepc"], new["mcause"], new["mtval"]), (BASE+12, cause, value))
                self.assertEqual((new["fetch"], new["addr"], new["mstatus"]), (1, 16, 0x1880))
                commits = [p for _, _, p in rows[1:] if p["retire"]]
                self.assertEqual([p["pc"] for p in commits], [BASE, BASE+4, BASE+8, 16, 20, 28])
                self.assertEqual((commits[-3]["rd_data"], commits[-2]["next_pc"]), (BASE+12, 28))
                self.assertEqual((commits[-1]["mstatus"], commits[-1]["rd_data"]), (0x1888, 0x56))

    def test_reset_wins_over_transfer_entry_and_writeback(self):
        triggers = {
            "store_reset_request": ("req_ready", "req_valid"),
            "load_reset_pending": (None, "rsp_ready"),
            "fetch_reset_error": ("rsp_error", "rsp_ready"),
            "load_reset_error": ("rsp_error", "rsp_ready"),
            "store_reset_error": ("rsp_error", "rsp_ready"),
            "load_reset_entry": (None, "trap"),
            "load_reset_csr": (None, "csr_write"),
            "load_reset_mret": (None, "retire"),
        }
        self.assertEqual({k for k in self.cases if "_reset_" in k}, set(triggers))
        for name, (pin, signal) in triggers.items():
            with self.subTest(name=name):
                rows = self.cases[name]
                event, = [(i, a, p) for i, a, p in rows[1:] if i["rst"]]
                inputs, after, before = event
                self.assertTrue(before[signal])
                if pin:
                    self.assertTrue(inputs[pin])
                self.assertEqual(inputs["rsp_valid"], int(pin == "rsp_error"))
                if name.endswith("mret"):
                    self.assertEqual(before["insn"], 0x30200073)
                self.assertEqual(after, rows[0][1])
                restart = rows[-1][2]
                self.assertEqual((restart["pc"], restart["rd_data"], restart["mstatus"]),
                                 (BASE, 1, 0x1800))
