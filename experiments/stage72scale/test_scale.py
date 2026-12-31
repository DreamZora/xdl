"""Validate retained evidence and guard against inflated synchronizer accounting."""
from copy import deepcopy
import json
from pathlib import Path
import unittest

from .compare import compare, validate
from .inventory import inventory


class CapacityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.preview = json.loads(Path(__file__).with_name("preview.json").read_text())

    def test_candidate(self):
        validate(self.preview)
        self.assertFalse(self.preview["quick"])
        self.assertEqual(self.preview["compiler"], "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616")

    def test_rc_matches_preview(self):
        rc = json.loads(Path(__file__).with_name("rc.json").read_text())
        self.assertEqual(rc["compiler"], "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a")
        self.assertFalse(rc["quick"])
        compare(self.preview, rc)
        for key in ("input", "checked", "ir"):
            other = deepcopy(rc)
            observed = other["native"]["r8"][key]
            observed["vectors" if key == "input" else "sha256"] = "stale"
            with self.assertRaisesRegex(ValueError, "r8 changed"):
                compare(self.preview, other)

    def test_damaged_receipts(self):
        for key, value in (("charged", 1049823), ("memory_bits", 0)):
            other = deepcopy(self.preview)
            other["scale"]["r8_handoff"]["success"]["shape"][key] = value
            with self.assertRaisesRegex(ValueError, "r8_handoff"):
                compare(self.preview, other)
        other = deepcopy(self.preview)
        del other["scale"]["n4b_poll"]["full"]
        with self.assertRaisesRegex(ValueError, "missing 99-slot"):
            validate(other)
        other = deepcopy(self.preview)
        other["scale"]["tree"]["edits"]["restore"]["first_sha256"] = "stale"
        with self.assertRaisesRegex(ValueError, "tree"):
            validate(other)

    def test_export_only_stages(self):
        # One level costs one signal to the expander, two bits of real state.
        ir = dict(top="Circuit", definitions=dict(Circuit=dict(
            module="Circuit",
            signals={"in": dict(role="input", width=1),
                     "xumi$q$meta": dict(role="register", width=1, next=0),
                     "q": dict(role="register", width=1, next=1)},
            nodes=[dict(op="ref", signal="in"), dict(op="ref", signal="xumi$q$meta")],
            sync_level=dict(q=dict(stages=["xumi$q$meta", "q"], source="in")),
        )))
        cost = inventory(ir)
        self.assertEqual((cost["charged"], cost["naive_export_charge"], cost["register_bits"]), (3, 6, 2))
        ir["definitions"]["Circuit"]["nodes"][1]["signal"] = "in"
        with self.assertRaisesRegex(ValueError, "synchronizer source"):
            inventory(ir)
