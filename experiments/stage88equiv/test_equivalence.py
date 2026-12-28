"""Reject mismatched binaries, probes, trace pointers and incomplete replay branches."""
from copy import deepcopy
import unittest

from .mapping import check_memory, check_r8, rtl_tokens
from .review import ARCHIVE, read, review


class Equivalence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(ARCHIVE)

    def test_full(self):
        review(self.data)

    def test_stale_or_incomplete(self):
        for field, value in (
                ("exports.programs.trial", self.data["exports"]["programs"]["rc2"]),
                ("exports.cases.r8.trial.files.ir", "a"*64),
                ("exports.cases.r6c.rc2.receipts.netmap.verified", ["map", "v", "sv"]),
                ("mapping.n4b.locations.gates", 0),
                ("mapping.r8.resets.pins", {}),
                ("hardware.r6c.projects.pipe/race.gates.sha256", "0"*64),
                ("hardware.n4b.profiles.irq.results.rtlil.replayed.mapped", 8152),
                ("hardware.r8.targets.sv.raw.sha256", "1"*64),
                ("probes.r6c.results.v.error", "sample 5"),
                ("faults.lost_frame.error", "")):
            with self.subTest(field=field):
                data = deepcopy(self.data)
                parts = field.split(".")
                row = data
                for key in parts[:-1]:
                    row = row[key]
                self.assertIn(parts[-1], row)
                row[parts[-1]] = value
                with self.assertRaises(ValueError):
                    review(data)


class Locations(unittest.TestCase):
    def test_shifted_synchronizer(self):
        stage = dict(role="sync_level", synchronizer=dict(stages=["xdl$pad$meta", "pad"]))
        unit = dict(signals=dict(pad=stage), instances={},
                    generated={"xdl$pad$meta": dict(role="sync_meta")})
        check_r8([], unit, {})
        stage["synchronizer"]["stages"].reverse()
        with self.assertRaises(ValueError):
            check_r8([], unit, {})

    def test_same_width_wrong_position(self):
        location = dict(line=1, column=2, end_column=4, name="aa")
        counts = {"sv": 0}
        files = {"sv": [b" aa bb"]}
        rtl_tokens(dict(sv=location), files, counts)
        self.assertEqual(counts["sv"], 1)
        location.update(column=5, end_column=7)
        with self.assertRaises(ValueError):
            rtl_tokens(dict(sv=location), files, counts)

    def test_memory_word_order(self):
        at = dict(line=1, column=1, end_column=5)
        ram = dict(at=at, width=8, depth=2, address_width=1, image=None, initial_sha256=None,
                   kind="ram", domain="sys", read=dict(at=at, address=0), write=None)
        words = [dict(name=f"xdl$bank${i}", line=i+9) for i in range(2)]
        entry = dict(ram, source=at, rtlil=dict(line=5, name="obj"), gates=dict(words=words),
                     read=dict(source=at, address=dict(source=at)))
        wires = {w["name"]: dict(line=w["line"], source=at, lsb=0, msb=7) for w in words}
        cell = dict(type="$mem_v2", line=5, source=at)
        unit = dict(memories=dict(bank=entry), netlists=dict(
            rtlil=dict(cells=dict(obj=cell)), gates=dict(wires=wires)))
        self.assertEqual(check_memory(unit, "bank", ram, [dict(at=at)]), 2)
        words.reverse()
        with self.assertRaises(ValueError):
            check_memory(unit, "bank", ram, [dict(at=at)])
