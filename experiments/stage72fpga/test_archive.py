"""Validate the checked-in candidate proof without invoking an EDA tool."""
from copy import deepcopy
import unittest

from . import HERE, digest
from .archive import audit, compare
from .evidence import validate


class Candidates(unittest.TestCase):
    def confirm(self, label, program, report, raw):
        folder = HERE / label
        self.assertEqual(digest(folder / "results.json"), report)
        self.assertEqual(digest(folder / "raw.json.gz"), raw)
        record = audit(folder)
        self.assertEqual(record["package"]["compiler"], program)
        self.assertEqual(record["machine"]["edits"]["differing_pins"], ["cfg_araddr", "cfg_arprot"])
        self.assertEqual(record["ecp"]["expanded"]["register_bits"], 3188)
        self.assertEqual(record["machine"]["measurements"]["off"]["expanded"]["register_bits"], 2353)
        changed = deepcopy(record)
        changed["machine"]["measurements"]["off"]["checked"]["elapsed_ns"] += 1
        self.assertFalse(compare(record, changed)["netmap_changed"])
        changed["machine"]["measurements"]["off"]["events"] -= 1
        with self.assertRaisesRegex(ValueError, "different off events"):
            compare(record, changed)
        changed = deepcopy(record)
        changed["hardware"]["targets"]["gates"]["guards"]["ram"] -= 1
        with self.assertRaisesRegex(ValueError, "incomplete gates"):
            validate(changed)
        changed = deepcopy(record)
        changed["ice"]["cases"]["swap"]["first"]["pin"] = 95
        with self.assertRaisesRegex(ValueError, "swap"):
            validate(changed)
        changed = deepcopy(record)
        changed["provenance"]["ecp"]["tools"]["compiler"] = "0"*64
        with self.assertRaisesRegex(ValueError, "mixed binaries"):
            validate(changed)

    def test_preview(self):
        self.confirm("preview",
                     "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616",
                     "bd341c93aa914966c5029d3cde3761a0a58e4d24f490fadeaccb15c9bc11bdbd",
                     "93634cd87cd4d6daf24fc45a5dbd2f4b66a1ac35553abfaa304517d02219df84")

    def test_candidate(self):
        self.confirm("candidate",
                     "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a",
                     "fa6e366ec59714dc2fa0575205b87db8538699ade89c730d96fd271a30f026a6",
                     "45976eb2d1ee1bcf893778c0969ff64441e789de0a43c215b342134c56834d36")
        old, new = audit(HERE / "preview"), audit(HERE / "candidate")
        self.assertNotEqual(old["binary"]["sha256"], new["binary"]["sha256"])
        self.assertEqual(new["package"]["version"], "1.0.0-rc.1")
        self.assertFalse(compare(old, new)["netmap_changed"])
