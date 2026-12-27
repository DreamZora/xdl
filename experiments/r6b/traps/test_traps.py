"""No compiler needed. Compare both sides of every edge to the separate ISA model."""
import unittest

from ..model import Core
from . import NEXT, PC, WRONG, plan


class TrapSchedule(unittest.TestCase):
    def test_reference(self):
        core = Core()
        for i, (pins, post, pre) in enumerate(plan().rows, 1):
            _, actual_post, actual_pre = core.step(pins)
            if i > 1:
                self.assertEqual(pre, actual_pre, f"before {i}")
            self.assertEqual(post, actual_post, f"after {i}")

    def test_same_edge_and_return(self):
        cases = plan()
        prefix = cases.rows[:cases.start["stalled_redirect"]-1]
        traps = [(i, pre["pc"], post["mepc"], post["mcause"]) for i, (_, post, pre)
                 in enumerate(prefix, 1) if pre["trap"]]
        self.assertEqual(traps, [(i, NEXT, NEXT, 0x80000000 | code)
                                 for i, code in [(16, 11), (20, 11), (24, 3), (28, 7)]])
        pins, _, before = prefix[15]
        self.assertEqual((before["rsp_ready"], pins["rsp_valid"], pins["rsp_error"]), (1, 1, 1))

    def test_redirect(self):
        cases = plan()
        rows = cases.rows[cases.start["stalled_redirect"]-1:cases.start["fetch_and_data_stalls"]-1]
        entry, = [(before, after) for _, after, before in rows if before["trap"]]
        self.assertEqual([obs["addr"] for obs in entry], [NEXT, NEXT])
        self.assertEqual(entry[1]["mepc"], PC+8)
        self.assertTrue(any(p["rsp_valid"] and p["rdata"] == WRONG for p, _, _ in rows))
        self.assertFalse(any(obs["write_en"] or obs["insn"] == WRONG for _, _, obs in rows))

    def test_exceptions_and_handlers(self):
        from .scenarios import EXCEPTIONS
        schedule = plan()
        for name, word, cause, value in EXCEPTIONS:
            pc = NEXT if name == "prefetch_error" else PC
            start = schedule.start[name]
            stop = min(i for i in schedule.start.values() if i > start)
            trace = schedule.rows[start-1:stop-1]
            (before, after), = [(pre, post) for _, post, pre in trace if pre["trap"]]
            self.assertEqual((before["pc"], before["insn"], before["interrupt"]), (pc, word, 0))
            self.assertEqual((after["mepc"], after["mcause"], after["mtval"]), (pc, cause, value))
            seen = [pre["rd_data"] for _, _, pre in trace if pre["csr_read"]]
            self.assertEqual(seen, [pc, cause, value, 0xFFFFFFFF])
            self.assertFalse(any(pre["retire"] and pre["pc"] == pc for _, _, pre in trace))

    def test_committed_effects(self):
        rows = plan().rows
        self.assertEqual(len(rows), 700)
        store_offers, stores, loads = [], [], []
        for n, (pins, after, before) in enumerate(rows, 1):
            if pins["rst"]:
                self.assertEqual(after["addr"], 0x80000000)
                self.assertEqual(after["mstatus"], 0x1800)
                self.assertFalse(after["mepc"] or after["mie"] or after["mscratch"])
                continue
            if before["trap"]:
                self.assertFalse(any(before[k] for k in
                                     ("retire", "csr_read", "csr_write", "rd_we", "wmask", "rmask")))
            if before["write_en"] and pins["req_ready"]:
                store_offers.append((before["addr"], before["wdata"]))
            if before["wmask"]:
                stores.append((n, before["wmask"], before["mem_data"]))
            if before["rmask"]:
                loads.append((n, before["rmask"], before["rd_data"]))
        self.assertEqual(store_offers, [(6, 0xC30000), (6, 0xFFFF0000)])
        self.assertEqual(stores, [(96, 12, 0xC30000)])
        self.assertEqual(loads, [(87, 8, 0xC3)])

    def test_first_difference_contract(self):
        from hashlib import sha256
        from ...stage6a.oracle import vectors_text
        from .check import FIRST, VECTORS
        from types import SimpleNamespace
        rows = plan().rows
        digest = sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest()
        self.assertEqual(digest, VECTORS)
        for number, phase, pin, required, injected in FIRST.values():
            self.assertEqual(rows[number-1][1 if phase == "after" else 2][pin], required)
            self.assertNotEqual(required, injected)

    def test_archive(self):
        from pathlib import Path
        import json
        from .check import FIRST, VECTORS, reference
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(report["vectors_sha256"], VECTORS)
        self.assertEqual(report["engines"], ["interpreter", "orc"])
        self.assertFalse(report["quick"])
        for key, expected in reference(plan()).items():
            self.assertEqual(report[key], expected)
        observed = {name: tuple(item["first_difference"]) for name, item in report["faults"].items()}
        self.assertEqual(observed, FIRST)
        self.assertEqual(set(report["hardware"]), {"sv", "v", "rtlil", "gates"})
        for key, fingerprint in report["mapping"]["sources"].items():
            self.assertEqual(report["fingerprints"][key], fingerprint)
        for unit in report["hardware"].values():
            self.assertEqual(unit["cells"], unit["metadata"] + unit["combinational"] + unit["flops"])
