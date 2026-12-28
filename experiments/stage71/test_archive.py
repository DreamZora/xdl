"""Challenge release coverage, position, engine and observation checks."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import FEEDBACK, HERE, edits, fingerprint, save
from .__main__ import validate
from .arithmetic import vectors


class Candidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE/"results.json").read_bytes())
        cls.data = cls.record["suites"]

    def test_scope(self):
        validate(self.data)
        self.assertEqual(self.record["feedback"], FEEDBACK)
        self.assertEqual({item for items in FEEDBACK.values() for item in items},
                         set("F01 F03 F08 F09 F12 F15 F16 F21 F31 F33 F34 F35 F36 F39".split()))
        identity = self.record["identity"]
        self.assertNotEqual(identity["programs"]["static"], identity["programs"]["orc"])
        self.assertEqual(len(identity["commit"]), 64)
        self.assertEqual(len(identity["receipt"]), 64)

    def test_planned_edits(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            edits.setup(work)
            names = [name for name, request in edits.requests(work)]
        self.assertEqual(len(names), 34)
        self.assertCountEqual(names, self.data["edits"])
        self.assertEqual(len(edits.BAD), 14)

    def test_exhaustive_arithmetic(self):
        rows = list(vectors())
        self.assertEqual(len({tuple(inputs.values()) for inputs, _ in rows}), 4096)
        self.assertEqual(fingerprint(rows), self.data["arithmetic"]["vectors"])
        for row, expected in rows:
            if row == dict(a=7, b=2, k=15):
                self.assertEqual(expected, dict(full_unsigned=14, full_signed=254, shifted=255, mask=255))

    def test_no_suite_can_be_omitted(self):
        for key in FEEDBACK:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mandatory"):
                validate({k: v for k, v in self.data.items() if k != key})

    def test_corruption(self):
        for key, mutation in [
            ("edits", lambda r: r["cross"]["primary"].update(line=2)),
            ("edits", lambda r: r["native-restore"].update(artifacts="unchanged")),
            ("edits", lambda r: r.update(swapped=r["pair"])),
            ("arithmetic", lambda r: r["hardware"].pop("gates")),
            ("arithmetic", lambda r: r["engines"]["orc"].update(status="skipped")),
            ("memory", lambda r: r.update(falling=0)),
            ("ranges", lambda r: r["counts"].update(unknown=0, safe=15)),
            ("source_map", lambda r: r["core"].pop()),
            ("multiclock", lambda r: r["totals"].update(simultaneous=0)),
            ("multiclock", lambda r: r["first"].pop("bad_bit")),
        ]:
            with self.subTest(key=key):
                data = deepcopy(self.data)
                mutation(data[key])
                with self.assertRaises(ValueError):
                    validate(data)

    def test_rc_identity_only(self):
        # The candidate archive stores exact hashes of the independently
        # generated file and every suite, reusing only proven identical data.
        rc = json.loads((HERE/"rc.json").read_bytes())
        self.assertEqual(sha256((HERE/"results.json").read_bytes()).hexdigest(), rc["preview"])
        self.assertEqual(rc["suites"], {k: fingerprint(v) for k, v in self.data.items()})
        self.assertEqual(rc["identity"]["version"], "xdl 1.0.0-rc.1")
        self.assertTrue(rc["identity"]["commit"].startswith("ef9672ee"))
        self.assertEqual(rc["identity"]["tools"], self.record["identity"]["tools"])
        self.assertEqual(rc["changed"], ["/identity/commit", "/identity/programs/orc",
                                         "/identity/programs/static", "/identity/receipt", "/identity/version"])
        for change in rc["changed"]:
            before, after = self.record, rc
            for component in change.strip("/").split("/"):
                before, after = before[component], after[component]
            self.assertNotEqual(before, after)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"results.json"
            save(path, dict(self.record, identity=rc["identity"]))
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), rc["results"])
