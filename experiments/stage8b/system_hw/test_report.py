"""Guard offline checks against treating a quick smoke test as a full run."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from .report import review, validate


class Report(unittest.TestCase):
    def test_subset(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"smoke.json"
            path.write_text(json.dumps(dict(projects={"r4c/basic": {"v": {}}})))
            with self.assertRaisesRegex(ValueError, "all ten"):
                review(path)

    def test_old_image_and_missing_storage(self):
        rom, ram = b"a"*1024, bytes(1024)
        case = SimpleNamespace(stage="r4c", reference=SimpleNamespace(rom=rom, ram=ram),
                               graph={"top": {}}, record={"children": 1})
        raw = dict(definitions=1, children=4,
                   boot=dict(constant_words=256, initial_sha256=sha256(rom).hexdigest()),
                   scratch=dict(data_flops=8192, initial_sha256=sha256(ram).hexdigest()))
        result = dict(raw=raw, mapped=dict(cells=23000, flops=8200), bytes=1, sha256="a"*64)
        validate(case, "gates", result)
        result["mapped"]["flops"] = 8191
        with self.assertRaisesRegex(ValueError, "netlist"):
            validate(case, "gates", result)
        raw["boot"]["initial_sha256"] = sha256(ram).hexdigest()
        with self.assertRaisesRegex(ValueError, "boot"):
            validate(case, "gates", result)
