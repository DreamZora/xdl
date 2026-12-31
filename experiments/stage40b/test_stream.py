import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest, encoded, resolve

from . import BURST, EMPTY, HERE, reference, schedule
from .project import generate


class Transactions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = schedule()
        cls.cases = {lag: reference(cls.rows, lag) for lag in (2, 3)}

    def test_continuous_zero_and_high_bit(self):
        self.assertEqual(BURST[0], 0)
        for lag, (views, stats) in self.cases.items():
            # Cycle 1 is reset. At cycle 2+lag after, the first zero word is visible.
            offset = 2*(2+lag)-1
            first = views[offset]
            self.assertEqual((first["present"], first["nonempty"], first["grant"]), (1, 0, 0))
            high = views[offset+2*BURST.index(1 << 64)]
            self.assertEqual((high["grant"], high["multiple"]), (1 << 64, 0))
            self.assertEqual(stats["continuous"], 2211)
            self.assertEqual(stats["min_visible"], lag)
            self.assertEqual(stats["min_latency"], lag+1)

    def test_stable_on_stall_and_full_exchange(self):
        for views, stats in self.cases.values():
            for (group, pins), a, b in zip(self.rows, views[::2], views[1::2], strict=True):
                if a["present"] and not pins["ready_out"]:
                    for key in ("present", "tag_out", "grant", "nonempty", "multiple"):
                        self.assertEqual(a[key], b[key], (group, key))
            self.assertGreater(stats["full_exchange"], 0)
            self.assertGreater(stats["max_latency"], stats["min_latency"])

    def test_reuse_after_flush(self):
        index = next(i for i, (g, _) in enumerate(self.rows) if g == "reuse")
        self.assertEqual(self.rows[index-2][1]["tag_in"], self.rows[index][1]["tag_in"])
        for lag, (views, stats) in self.cases.items():
            self.assertEqual(views[2*index-2:2*index], [EMPTY, EMPTY])
            first = 2*(index+lag)+1
            self.assertFalse(any(v["present"] for v in views[2*index:first]))
            self.assertEqual(views[first]["grant"], 1 << 64)
            self.assertGreater(stats["reset_while_ready"], 0)
            self.assertGreater(stats["cancelled_while_ready"], 0)

    def test_reject_early_drop(self):
        broken = list(self.rows)
        index = next(i for i, (g, _) in enumerate(broken) if g == "blocked") + 5
        group, pins = broken[index]
        broken[index] = group, dict(pins, offer=0)
        for lag in self.cases:
            with self.assertRaisesRegex(ValueError, "unstable source"):
                reference(broken, lag)

    def test_one_choice_binds_manifest_core_and_expected_events(self):
        records = json.loads((HERE/"results.json").read_bytes())["cases"]
        with TemporaryDirectory() as scratch:
            for lag, radix in ((2, "8x9"), (3, "8")):
                directory = Path(scratch)/radix
                project = resolve(generate(directory, radix))
                self.assertEqual(project.params, {"L": lag})
                self.assertIn(f"where L == {lag}", project.source.read_text())
                self.assertEqual(project.source.read_text().split(" {\n", 1)[1],
                                 (HERE/"Dispatch.xum").read_text().split(" {\n", 1)[1])
                self.assertEqual(digest(project.dependencies["probe"].source),
                                 records[f"{lag}-normal"]["files"]["Probe.xum"])
                events = [json.loads(line) for line in project.tests["latency"].read_text().splitlines()]
                expected, _ = self.cases[lag]
                self.assertEqual([e["expect"] for e in events], expected[:144])
                with self.assertRaises(FileExistsError):
                    generate(directory, radix)

    def test_locked_project_can_replay_through_the_last_drain(self):
        records = json.loads((HERE/"locked.json").read_bytes())
        with TemporaryDirectory() as scratch:
            for lag, radix in ((2, "8x9"), (3, "8")):
                project = resolve(generate(Path(scratch)/radix, radix, full=True))
                expected, _ = self.cases[lag]
                events = [json.loads(line) for line in project.tests["latency"].read_text().splitlines()]
                self.assertEqual(len(events), 8792)
                self.assertEqual([e["inputs"] for e in events],
                                 [dict(pins, clk=c) for _, pins in self.rows for c in (0, 1)])
                self.assertEqual([e["expect"] for e in events], expected)
                rows = [dict(event=i, after=value) for i, value in enumerate(expected, 1)]
                end = dict(engine="interpreter", checked=8792, events=8792, status="ok")
                trace = records[radix]["units"]["@root"]["traces"]["latency"]
                self.assertEqual(trace, dict(end, sha256=sha256(encoded(rows + [end])).hexdigest()))
