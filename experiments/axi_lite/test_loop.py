import unittest

from types import SimpleNamespace

from ..stage6a.oracle import vectors_text
from ..syntax.verify_rtl import ROOT
from .loop import short, vectors


class LoopTest(unittest.TestCase):
    def test_standalone_trace(self):
        rows = list(short())
        self.assertEqual(len(rows), 9)
        self.assertEqual((ROOT / "examples/axi_lite/short.jsonl").read_text(),
                         vectors_text(SimpleNamespace(vectors=rows)))
        self.assertEqual([after["effects"] for _, after, _ in rows], [0, 0, 1, 1, 1, 2, 2, 2, 2])
        for _, after, _ in rows[5:8]:
            self.assertEqual((after["image"], after["rsp_data"], after["rsp_valid"]), (0, 42, 1))

    def test_reject_before_destructive_read(self):
        rows = list(vectors())
        for sample, address in ((17, 0x1005), (21, 0x1006)):
            pins, after, before = rows[sample - 1]
            self.assertEqual(pins["addr"], address)
            self.assertTrue(before["req_ready"] and pins["req_valid"])
            self.assertTrue(after["rsp_valid"] and after["rsp_error"])
            self.assertEqual((after["image"], after["effects"]), (0xCDEF9978, 3))
        reply = rows[37][1]
        self.assertEqual((reply["rsp_data"], reply["image"], reply["effects"]),
                         (0xCDEF9978, 0, 4))
        for pins, after, before in rows[38:47]:
            self.assertFalse(pins["rsp_ready"])
            self.assertEqual(before, reply)
            self.assertEqual(after, reply)

    def test_stalls_and_reset(self):
        rows = list(vectors())
        self.assertEqual(len(rows), 69)
        requests = replies = errors = cancelled = 0
        for i, (pins, after, before) in enumerate(rows):
            if pins["rst"]:
                cancelled += before["rsp_valid"]
                self.assertFalse(after["rsp_valid"] or after["effects"] or after["image"])
                continue
            self.assertEqual(before, rows[i-1][1])
            if pins["req_valid"]:
                if before["req_ready"]:
                    requests += 1
                else:
                    self.assertEqual(pins, dict(rows[i+1][0], rst=0, rsp_ready=pins["rsp_ready"]))
            if before["rsp_valid"] and pins["rsp_ready"]:
                replies += 1
                errors += before["rsp_error"]
        self.assertEqual((requests, replies, errors, cancelled), (17, 16, 6, 1))
        self.assertEqual(rows[-1][1]["effects"], 2)
