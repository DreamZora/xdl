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
