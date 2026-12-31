"""Probe unsupported IR and trace sensitivity without requiring a compiler."""
import unittest

from .purity import combinational, rejection
from .traffic import code, rows


def fake(child=None):
    at = dict(line=1, column=1)
    return dict(source="T.xum", format="xumi-ir-v1", at=at, domains={}, latch=None,
                sync_level={}, signals={}, nodes=[dict(op="const")],
                instances={} if child is None else
                {"z": dict(at=at, definition=child, controls={}, domain=None)})


class TestPurity(unittest.TestCase):
    def test_descendants(self):
        defs = {"top": fake("leaf"), "leaf": fake()}
        self.assertEqual(combinational(defs, "top"), ["leaf", "top"])
        for edit, reason in [
            (dict(nodes=[dict(op="future")]), "unsupported operator"),
            (dict(new_attribute=True), "unsupported structure"),
            (dict(domains={"a": {}}), "clock domain"),
            (dict(sync_level={"a": {}}), "level-sensitive"),
            (dict(signals={"x": dict(role="register", at=dict(line=3, column=4))}),
             "non-combinational signal"),
        ]:
            defs["leaf"] = fake() | edit
            self.assertEqual(rejection(defs, "top", reason)["path"], "top.z")
        defs["leaf"] = fake("top")
        self.assertEqual(rejection(defs, "top", "recursive")["path"], "top.z.z")

    def test_history(self):
        trace = rows("user")
        self.assertEqual(len(trace), 649)
        self.assertEqual(trace[2]["expect"]["ready"], 1)
        self.assertEqual(trace[3]["expect"]["saved"], code(0xaa, 8, False))
        self.assertEqual(trace[4]["expect"]["ready"], 3)
        self.assertEqual(trace[-1]["expect"]["ready"], 0)
        for shift in (0, 8):
            self.assertEqual({(r["inputs"]["words"] >> shift) & 255 for r in trace[7:263]},
                             set(range(256)))
        for a, b in zip(trace, rows("swap"), strict=True):
            self.assertEqual(a["inputs"], b["inputs"])
            self.assertEqual(a["expect"]["ready"], b["expect"]["ready"])
            self.assertEqual(a["expect"]["codes"] ^ b["expect"]["codes"], 65535)
            if a["inputs"]["rst"]:
                self.assertEqual(a["expect"]["ready"] | a["expect"]["saved"], 0)
