"""Distinguish loop iterations from fetched-but-discarded words."""
import unittest

from ...mcu.audit import ROM
from ...r5 import Event, Trace
from .fetches import classify, metrics, physical


def row(**update):
    idle = dict(s0_arvalid=0, s0_arready=1, s0_rvalid=0, s0_rready=1, s0_rresp=0, retire=0)
    return {}, {}, idle | update


class Fetches(unittest.TestCase):
    def setUp(self):
        self.rows = [({}, {}, None)]
        for addr in (ROM, ROM+4, ROM):
            self.rows.extend((row(s0_arvalid=1, s0_araddr=addr), row(s0_rvalid=1, s0_rdata=addr-ROM)))
            if addr == ROM:
                self.rows.append(row(retire=1, pc=addr, insn=0))
        self.trace = Trace(tuple(Event(n, "transfer", ("F", ROM, 0, 0, 0)) for n in (3, 8)),
                           (), b"", b"")
        self.lost = dict(issue=4, response=6, address=ROM+4, reason="redirect")

    def test_loop_and_redirect(self):
        report = metrics(self.rows, self.trace, overlap=1, discarded=[self.lost])
        self.assertEqual([report[k] for k in ("physical", "retired", "repeated", "discarded")],
                         [3, 2, 1, 1])
        self.assertEqual(report["causes"], {"redirect": 1})

    def test_non_unique_fetch(self):
        for lost in ([self.lost]*2, [dict(self.lost, address=ROM, issue=1, response=8)],
                     [dict(self.lost, issue=6)]):
            with self.subTest(lost=lost), self.assertRaisesRegex(ValueError, "discarded fetch"):
                classify(physical(self.rows), lost)

    def test_reply_and_retirement(self):
        with self.assertRaisesRegex(ValueError, "retired words"):
            metrics(self.rows, self.trace)
        with self.assertRaisesRegex(ValueError, "undrained"):
            physical(self.rows[:2])
        self.rows[2][2]["s0_rresp"] = 2
        with self.assertRaisesRegex(ValueError, "unexpected ROM response"):
            physical(self.rows)
