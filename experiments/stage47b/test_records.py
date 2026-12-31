import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from xumi_tools.records import Catalog
from . import HERE


class Records(TestCase):
    def test_public_members(self):
        data = Catalog(HERE / "records.json").public()
        pixel = data["records"]["Pixel"]
        self.assertEqual([(m["path"], m["low"], m["high"]) for m in pixel["members"]], [
            ("strength", 0, 7), ("axis[0].pos", 8, 10), ("axis[1].pos", 11, 13), ("last", 14, 14)])
        self.assertEqual([p.split("#")[1] for p in pixel["members"][2]["origins"]],
                         ["/records/Pixel/fields/1", "/records/Position/fields/0"])
        stream = data["interfaces"]["Stream8"]["members"]
        self.assertEqual([(m["direction"], m["path"], m["type"], m["low"]) for m in stream], [
            ("forward", "valid", "bit", 0), ("forward", "data", "uint[8]", 1),
            ("reverse", "ready", "bit", 0)])

    def test_unit_width_types(self):
        catalog = Catalog(HERE / "records.json")
        flags = catalog.codec("Flags")
        self.assertIn("in value_code: uint[1]", flags)
        self.assertIn("drive read_code = slice(raw_word, 1, 1)", flags)
        self.assertIn("drive read_valid = bit_at(raw_word, 0)", flags)
        self.assertIn("out packed_word: uint[1]", catalog.codec("One"))
        self.assertIn("out packed_word: bit", catalog.codec("Accept"))

    def test_rejections(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for reason, fields in (
                ("overlap", [["a", 0, "bit"], ["b", 0, "bit"]]),
                ("gap", [["a", 1, "bit"]]),
                ("missing bits", [["a", 0, "bit"]]),
                ("recursive", [["a", 0, "Test"]]),
                ("count", [["a", 0, "bit", True]]),
                ("count", [["a", 0, "bit", 0]]),
                ("beyond", [["a", 0, "uint[4097]"]]),
                ("data type", [["a", 0, "uint[0]"]]),
                ("data type", [["a", 0, "clock"]]),
                ("duplicate", [["a", 0, "bit"], ["a", 1, "bit"]]),
                ("ambiguous", [["a", 0, "bit", 1], ["a_0", 1, "bit"]]),
            ):
                path.write_text(json.dumps(dict(records=dict(Test=dict(width=2, fields=fields)))))
                with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, reason):
                    Catalog(path)
            path.write_text('{"records": {}, "records": {}}')
            with self.assertRaisesRegex(ValueError, "duplicate key"):
                Catalog(path)
            path.write_text(json.dumps(dict(
                records=dict(A=dict(width=1, fields=[["a", 0, "bit"]])),
                interfaces=dict(F=dict(forward="A", reverse="A")))))
            with self.assertRaisesRegex(ValueError, "two directions"):
                Catalog(path)
