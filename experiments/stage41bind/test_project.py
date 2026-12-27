"""Rebuild source, checked trace and per-transaction evidence without a compiler."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.project import digest, encoded, resolve
from ..stage30c.measure import load
from . import HERE, MUL, PIPE, STAGES, caller, multiplier
from .project import fault_targets, generate
from .traffic import BURST, reference, summary, transfers


def fingerprint(data):
    return sha256(encoded(data)).hexdigest()


class Alignment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replay = {n: reference(n) for n in STAGES}
        cls.report = load(HERE/"results.json")

    def test_bound_sources_and_lock(self):
        self.assertEqual(self.report["sources"], {p.name: digest(p) for p in (PIPE, MUL)})
        self.assertEqual(set(self.report["cases"]), {"pipe3", "pipe4"})
        self.assertEqual(multiplier(3).split(") {")[0], multiplier(4).split(") {")[0])
        self.assertNotEqual(multiplier(3), multiplier(4))
        with TemporaryDirectory() as tmp:
            for n in STAGES:
                work = Path(tmp)/str(n)
                manifest = generate(work, n)
                project = resolve(manifest)
                self.assertEqual(project.params, {"STAGES": n})
                self.assertIn(f"where STAGES == {n}", caller(n))
                self.assertEqual(project.dependencies["mul"].source.read_text(), multiplier(n))
                files = self.report["cases"][f"pipe{n}"]["files"]
                self.assertEqual({key: digest(work/key) for key in files if key != "xdl.lock"}
                                 | {"xdl.lock": fingerprint(project.lock())}, files)
                with self.assertRaises(FileExistsError):
                    generate(work, n)
        for function in (caller, multiplier, reference):
            with self.assertRaises(ValueError):
                function(2)

    def test_observations(self):
        for n, (events, records, stats) in self.replay.items():
            case = self.report["cases"][f"pipe{n}"]
            self.assertEqual(case["stages"], n)
            self.assertEqual(len(events), 8754)
            self.assertEqual(case["statistics"], stats)
            self.assertEqual(case["inputs"], fingerprint([e["inputs"] for e in events]))
            views = [e["expect"] for e in events]
            self.assertEqual(transfers(events, views), records)
            for key, value in summary(records).items():
                self.assertEqual(case[key], value)
            rows = [dict(event=i, after=view) for i, view in enumerate(views, 1)]
            end = dict(status="ok", engine="interpreter", events=len(rows), checked=len(rows))
            self.assertEqual(case["trace"], dict(**end, sha256=fingerprint(rows + [end])))
            self.assertEqual(views[0], dict(ready_in=1, valid_out=None, seq_out=None, y=None))
            self.assertTrue(all(None not in view.values() for view in views[1:]))

    def test_latency_and_cancellation(self):
        self.assertEqual([e["inputs"] for e in self.replay[3][0]], [e["inputs"] for e in self.replay[4][0]])
        for n, (_, records, stats) in self.replay.items():
            self.assertEqual(len(records), stats["accepted"])
            self.assertEqual(stats["peak"], n)
            self.assertEqual(stats["accepted"], 2806)
            self.assertEqual(stats["max_burst"], len(BURST))
            for i, row in enumerate(records[:len(BURST)], 2):
                self.assertEqual((row["accepted"], row["visible"], row["delivered"]),
                                 (i, i+n-1, i+n))
            self.assertTrue(any("visible" in row and "reset" in row for row in records))
            self.assertTrue(any("visible" not in row and "reset" in row for row in records))
            for row in records:
                self.assertNotEqual("reset" in row, "delivered" in row)
                if "visible" in row:
                    self.assertGreaterEqual(row["visible"], row["accepted"]+n-1)
                    self.assertGreater(row.get("reset", row.get("delivered")), row["visible"])

    def test_injected_errors(self):
        for n, (events, _, _) in self.replay.items():
            faults = self.report["cases"][f"pipe{n}"]["faults"]
            self.assertEqual(faults["wrong_param"], "E_CONSTRAINT")
            self.assertEqual(faults["repin_locked"], "E_LOCK")
            self.assertEqual(faults.get("hold_locked"), "E_LOCK" if n == 4 else None)
            for name, (event, signal, want, got) in fault_targets(n).items():
                line = events[event-1]
                self.assertEqual(faults[name], dict(kind="event", phase="after", signal=signal,
                                                   expected=want, actual=got, index=event, inputs=line["inputs"]))
                self.assertEqual(line["expect"][signal], want)
                self.assertNotEqual(want, got)
                self.assertEqual(line["inputs"]["clk"], 1)

    def test_wrong_response_or_missing_drain_rejected(self):
        events = self.replay[4][0]
        outputs = [e["expect"] for e in events]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            transfers(events, outputs[:-1])
        with self.assertRaisesRegex(ValueError, "pending"):
            transfers(events[:-2], outputs[:-2])
        stall = next(i for i in range(2, len(events), 2) if outputs[i]["valid_out"] and
                     not events[i]["inputs"]["ready_out"] and not events[i]["inputs"]["rst"])
        blocked = outputs.copy()
        blocked[stall+1] = dict(blocked[stall+1], valid_out=0)
        with self.assertRaisesRegex(ValueError, "while blocked"):
            transfers(events, blocked)
        outputs[9] = dict(outputs[9], seq_out=2)
        with self.assertRaisesRegex(ValueError, "wrong head"):
            transfers(events, outputs)
