"""Offline edition check for the original lock and the live rejection control."""
from hashlib import sha256
import json
import unittest

from xumi_tools.project import digest
from ...stage76 import lines
from . import FILES, HERE, LIB, ROOT, SOURCE, TOP, UNUSED, WIDTHS, vectors
from .__main__ import RC1


class Receipt(unittest.TestCase):
    def test_pinned_upgrade(self):
        path = HERE/"results.json"
        self.assertEqual(digest(path), "cfaa31df67851e26bcf45c2fae37a12ead87c080ea5e7131f9e126c589ced4bb")
        data = json.loads(path.read_bytes())
        self.assertEqual(data["rc1"]["compiler"], RC1)
        self.assertEqual(data["compiler"], "f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096")
        self.assertEqual(data["top"], digest(HERE/TOP))
        lock = HERE/"rc1-lock.json"
        self.assertEqual(data["lock"], digest(lock))
        inputs = json.loads(lock.read_bytes())["imports"]
        self.assertEqual(data["sources"], {k: row["sha256"] for k, row in inputs.items()})
        self.assertEqual(data["sources"], {k: digest(ROOT/k) for k in FILES})
        for w in WIDTHS:
            case = data["cases"][str(w)]
            self.assertEqual(case["instance"], f"std$numeric$$XNarrow$W${w}$N$8")
            self.assertEqual(case["vectors"], sha256(lines(vectors(w, False)).encode()).hexdigest())
            self.assertEqual(case["result128"], dict(raw=128, limited=127, exceeded=1))
        faults = data["faults"]
        self.assertEqual(faults["stale"], dict.fromkeys((LIB, SOURCE, UNUSED), "E_LOCK"))
        self.assertEqual(faults["reverse"], "E_LOCK")
        self.assertNotEqual(data["lock"], faults["lock"])
        self.assertEqual(faults["changed"]["signature"], data["cases"]["9"]["signature"])
        self.assertEqual(faults["changed"]["result128"], dict(raw=128, limited=128, exceeded=1))
