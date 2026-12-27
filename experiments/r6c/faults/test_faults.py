"""Independent checks of prefix boundaries and why each first difference matters."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...syntax.verify_rtl import ROOT
from .. import single
from . import DROPPED_RESET, FAULTS, calendar, where


class Faults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.ranges = calendar()

    def test_same_workload(self):
        reference = json.loads(Path(single.__file__).with_name("results.json").read_text())
        self.assertEqual(self.rows[:4726], single.rows())
        self.assertEqual(len(self.rows), 4811)
        text = vectors_text(SimpleNamespace(vectors=self.rows))
        self.assertEqual(sha256(text.encode()).hexdigest(), reference["vectors_sha256"])
        self.assertEqual(where(self.ranges, 48), dict(group="split_src", local_sample=2))
        self.assertEqual(where(self.ranges, 97), dict(group="split_dst", local_sample=2))
        self.assertEqual(where(self.ranges, 992), dict(group="write_error", local_sample=22))
        self.assertEqual(where(self.ranges, 4778), dict(group="early", local_sample=7))
        with self.assertRaises(ValueError):
            where(self.ranges, len(self.rows)+1)

    def test_replacements_and_diagnostics(self):
        texts = {Path(p).name: (ROOT / p).read_text() for p in single.SOURCES}
        modified = set()
        for name, (file, old, new, (n, phase, pin, want, got)) in FAULTS.items():
            with self.subTest(name=name):
                self.assertEqual(texts[file].count(old), 1)
                modified.add(edit(texts[file], old, new))
                self.assertEqual(phase, "after")
                self.assertEqual(self.rows[n-1][1][pin], want)
                self.assertNotEqual(want, got)
                self.assertTrue(0 <= got < 1 << single.OUTPUTS[pin])
        self.assertEqual(len(modified), 20)

    def test_both_page_limits(self):
        for n, port, room in ((48, "src", 4), (97, "dst", 8)):
            pins, post, _ = self.rows[n-1]
            self.assertEqual(4096 - pins[port] % 4096, room)
            self.assertEqual((post["arlen"]+1) * 4, room)
            self.assertLess(room, 16)
            self.assertGreater(pins["length"], 16)
        pins, post, _ = self.rows[39]
        self.assertEqual((pins["wready"], post["wlast"], post["wstrb"]), (1, 1, 7))
        self.assertEqual(self.rows[25][0]["length"], 23)

    def test_independent_write_handshakes(self):
        pins, post, pre = self.rows[50]
        self.assertEqual((pre["awvalid"], pre["wvalid"], pins["awready"], pins["wready"]), (1, 1, 0, 1))
        self.assertEqual((post["awvalid"], post["wvalid"], post["bready"]), (1, 0, 0))
        pins, post, pre = self.rows[100]
        self.assertEqual((pins["awready"], pins["wready"], pre["wdata"], post["wdata"]),
                         (1, 0, 0xF3AA6118, 0xF3AA6118))
        self.assertEqual(self.rows[107][1]["wdata"], 0x17CE853C)

    def test_complete_even_after_read_error(self):
        group = self.rows[869:873]
        self.assertEqual([i["rresp"] for i, _, _ in group], [2, 0, 0, 0])
        self.assertEqual([p["rready"] for _, _, p in group], [1, 1, 1, 1])
        self.assertEqual([p["busy"] for _, p, _ in group], [1, 1, 1, 0])
        self.assertEqual([p["error"] for _, p, _ in group], [0, 0, 0, 1])
        self.assertTrue(all(not (p["awvalid"] or p["wvalid"]) for _, p, _ in group))
        self.assertEqual(self.rows[932][0]["rresp"], 3)
        self.assertEqual(self.rows[991][0]["bresp"], 2)

    def test_reset_over_final_success(self):
        n, _, _, _, _ = DROPPED_RESET
        pins, post, pre = self.rows[n-1]
        self.assertEqual((pins["rst"], pins["bvalid"], pre["bready"], pins["bresp"]), (1, 1, 1, 0))
        self.assertEqual(post, single.IDLE)
        self.assertEqual(self.rows[n][0]["start"], 1)
        self.assertEqual(self.rows[n][1]["arvalid"], 1)
