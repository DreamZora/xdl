import unittest

from .registers import register_vectors, source
from .oracle import WORDS, alu_vectors, decode, decode_vectors, imm_vectors, lane_vectors


class Components(unittest.TestCase):
    def test_complete_decode(self):
        self.assertEqual({r["kind"] for _, r in decode_vectors()}, set(range(41)))
        self.assertEqual([decode(w)["kind"] for w in WORDS],
                         [1, 19, 19, 28, 19, 6, 18, 13, 19, 18, 3])
        for word in (0x02000033, 0x0000100f, 0x00002073, 0x00008073):
            self.assertEqual(decode(word)["kind"], 0)

    def test_offset_alignment(self):
        for i, o in imm_vectors():
            if i["insn"] & 127 in (0x63, 0x6f):
                self.assertEqual(o["imm"] & 1, 0)
        for i, o in lane_vectors():
            if not o["aligned"]:
                self.assertEqual(o, dict(aligned=0, load=0, byte_en=0, wdata=0))

    def test_bank(self):
        rows = list(register_vectors())
        self.assertIsNone(rows[0][1])
        self.assertEqual(len({(p["rs1"], p["rs2"]) for p, _, _ in rows}), 1024)
        self.assertEqual(rows[33][1], {"q1": 0, "q2": 2})
        self.assertEqual(rows[33][2], rows[33][1])
        for linear in (True, False):
            text = source(linear=linear)
            self.assertEqual(text.count("reg x"), 31)
            self.assertEqual(text.count("next x"), 31)
            self.assertEqual(text.count("let q"), 62)

    def test_signedness(self):
        operations = {i["op"]: o["y"] for i, o in alu_vectors()
                      if i["a"] == 0x80000000 and i["b"] == 31}
        self.assertEqual((operations[2], operations[3]), (1, 0))
        self.assertEqual((operations[5], operations[13]), (1, 0xffffffff))
