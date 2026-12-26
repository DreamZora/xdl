"""Check the interrupt schedule by architectural rules and transfer accounting."""
import unittest

from ..rv32.contract import BASE
from . import local


class IrqBoundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows, spans = local.suite()
        cls.cases = {name: rows[span["first"]-1:span["last"]] for name, span in spans.items()}

    def test_interrupt_entry_and_priority(self):
        entries = {}
        for name, rows in self.cases.items():
            entries[name] = []
            for pins, after, before in rows:
                pending = pins["meip"] << 11 | pins["mtip"] << 7 | pins["msip"] << 3
                self.assertEqual((before["mip"], after["mip"]), (pending, pending))
                if pins["rst"] or not before["interrupt"]:
                    continue
                self.assertEqual((before["trap"], before["mstatus"] & 8), (1, 8))
                for key in ("req_valid", "rsp_ready", "fetch", "write_en", "addr", "strb",
                            "size_code", "wdata", "retire", "rd_we", "csr_read", "csr_write",
                            "insn", "next_pc", "rmask", "wmask"):
                    self.assertEqual(before[key], 0, f"{name}: {key}")
                cause = after["mcause"]
                self.assertEqual(cause >> 31, 1)
                index = cause & 0x7fffffff
                entries[name].append(index)
                self.assertNotEqual((before["mie"] & pending) & (1 << index), 0)
                self.assertEqual((after["mepc"], after["mtval"], after["mstatus"]),
                                 (before["pc"], 0, 0x1880))
                self.assertEqual((after["req_valid"], after["addr"]), (1, before["mtvec"]))
        self.assertEqual(entries["priority"], [11, 11, 3, 7])
        self.assertEqual(entries["masking"], [3])
        self.assertEqual(entries["fresh"], [7])
        self.assertFalse(entries["live_read"])

    def test_csr_suppression_and_mret_immediacy(self):
        rows = self.cases["priority"]
        csrs = [(old, new) for _, new, old in rows if old["csr_write"]]
        self.assertEqual([p["insn"] >> 20 for p, _ in csrs], [0x305, 0x304, 0x344, 0x300])
        self.assertEqual(csrs[1][1]["mie"], 0x888)
        self.assertEqual((csrs[2][0]["rd_data"], csrs[2][1]["mip"]), (0x888, 0x888))
        self.assertEqual(csrs[-1][1]["interrupt"], 1)
        returns = [new for _, new, old in rows if old["retire"] and old["insn"] == local.MRET]
        self.assertEqual([p["interrupt"] for p in returns], [1, 1, 1, 0])
        self.assertTrue(all(p["mstatus"] == 0x1888 for p in returns))
        self.assertEqual(returns[-1]["addr"], BASE+28)

    def test_pending_is_sampled_on_read_commit(self):
        rows = self.cases["live_read"]
        before_wb, = [a for _, a, _ in rows if a["csr_read"]]
        committed, = [p for _, _, p in rows if p["csr_read"]]
        self.assertEqual((before_wb["mip"], before_wb["rd_data"]), (0, 0))
        self.assertEqual((committed["mip"], committed["rd_data"]), (0x800, 0x800))
        self.assertEqual(rows[-1][2]["rd_data"], 0x801)

    def test_stalled_requests_and_return_pc(self):
        for kind in ("fetch", "load", "store"):
            with self.subTest(kind=kind):
                rows = self.cases[kind + "_success"]
                held = [p for ins, _, p in rows if not ins["rst"] and p["req_valid"] and not ins["req_ready"]]
                self.assertEqual(len(held), 2)
                for key in ("fetch", "addr", "write_en", "size_code", "strb", "wdata"):
                    self.assertEqual(held[0][key], held[1][key])
                if kind == "fetch":
                    self.assertEqual([p["mip"] for p in held], [0, 0x800])
                transfers = [p for i, _, p in rows if p["req_valid"] and i["req_ready"]
                             and not p["fetch"]]
                self.assertEqual(len(transfers), int(kind != "fetch"))
                i, = [j for j, (_, _, p) in enumerate(rows) if p["interrupt"]]
                wb = rows[i-1][2]
                self.assertEqual((wb["retire"], wb["pc"], wb["next_pc"]),
                                 (1, local.PC, local.NEXT))
                self.assertEqual(rows[i][1]["mepc"], local.NEXT)
                self.assertEqual(rows[-1][2]["pc"], local.NEXT)
                self.assertEqual(rows[-1][2]["rd_data"], 0xe8 if kind == "load" else 0x56)

    def test_synchronous_error_wins_then_external_retriggers(self):
        for kind, number, addr in (("fetch", 1, local.PC), ("load", 5, 7), ("store", 7, 6)):
            with self.subTest(kind=kind):
                rows = self.cases[kind + "_fault"]
                entries = [(p, a) for _, a, p in rows if p["trap"]]
                self.assertEqual([p["interrupt"] for p, _ in entries], [0, 1])
                old, new = entries[0]
                self.assertEqual((old["mip"], old["pc"], old["retire"]), (0x800, local.PC, 0))
                self.assertEqual((new["mcause"], new["mepc"], new["mtval"]),
                                 (number, local.PC, addr))
                self.assertEqual(entries[1][1]["mepc"], 28)
                self.assertEqual((rows[-1][2]["pc"], rows[-1][2]["rd_data"]), (28, 0x56))

    def test_withdrawn_pulse_and_reset_cancellation(self):
        for kind in ("fetch", "load", "store"):
            rows = self.cases[kind + "_pulse"]
            self.assertTrue(any(p["mip"] and p["rsp_ready"] for _, _, p in rows))
            self.assertFalse(any(p["trap"] for _, _, p in rows))
        for name in ("reset_entry", "fetch_reset", "load_reset", "store_reset"):
            rows = self.cases[name]
            i, = [j for j, (pins, _, _) in enumerate(rows) if j and pins["rst"]]
            pre, after = rows[i][2], rows[i][1]
            self.assertEqual(pre["mip"], 0x800)
            self.assertEqual(pre["interrupt"] if name == "reset_entry" else pre["rsp_ready"], 1)
            self.assertEqual({k: after[k] for k in local.RESET}, local.RESET)
            self.assertEqual((after["addr"], after["req_valid"], after["interrupt"]), (BASE, 1, 0))
            self.assertEqual((rows[-1][2]["pc"], rows[-1][2]["rd_data"]), (BASE, 1))
