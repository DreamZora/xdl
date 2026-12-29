"""Do not let an old trial, partial trace, failed restoration or reordered row pass."""
from copy import deepcopy
import unittest

from ..stage88equiv import PROGRAMS as OLD
from .edges import canonical
from .review import RESULT, read, records, review


class TypedRows(unittest.TestCase):
    def test_json_is_exact_even_for_unusual_names(self):
        raw = '{\n  "层": "存"\n}\n'.encode()
        self.assertEqual(canonical(raw), {"层": "存"})
        for bad in [raw[:-1], raw + b"\n", b'{"a":0,"a":0}\n',
                    b'{\n  "b": 1,\n  "a": 2\n}\n']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                canonical(bad)


class Replays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(RESULT)

    def test_integrated(self):
        review(self.data)

    def test_mismatches(self):
        for field, value in (
                ("programs.B", OLD["trial"]),
                ("hardware.r6c.tools.compiler_sha256", OLD["rc2"]),
                ("hardware.r6c.inputs.pipe/race.collisions", 0),
                ("hardware.n4b.profiles.irq.results.rtlil.replayed.mapped", 1),
                ("hardware.r8.targets.gates.raw.sha256", "0"*64),
                ("hardware.r8.targets.rtlil.mapped.compile_ns", True),
                ("exports.r8.B.files.netmap", "0"*64),
                ("exports.n4b.A.receipts.map.verified", ["map"]),
                ("mapping.r8.resets.pins", {}),
                ("probes.n4b.results.v.error", ""),
                ("faults.lost_frame.error", ""),
                ("edges.B.errors.Big.xdl/stdout", ""),
                ("edges.A.modes.plain.words", []),
                ("edges.B.sessions.session-v1", "0"*64)):
            with self.subTest(field=field):
                data = deepcopy(self.data)
                row = data
                while field not in row:
                    key, field = field.split(".", 1)
                    row = row[key]
                row[field] = value
                with self.assertRaises(ValueError):
                    records(data)

    def test_unpaired_timing_is_not_an_equivalence_gate(self):
        data = deepcopy(self.data)
        data["hardware"]["r8"]["targets"]["sv"]["mapped"]["compile_ns"] += 1
        records(data)
