"""Audit the paired acquisition contract independently of observed performance."""
import unittest

from ...stage83legacy import read
from ...stage87mixed.__main__ import schedule
from . import HERE, MODES, paired
from .report import PRIOR, order, review_controls, startup


def rows():
    source = dict(first=75, wall=80, cpu=60, wait=1)
    for cpu, i, name, label, mode in paired():
        start = dict(launch=10, barrier=1, write=20, to_first=95, to_reply=100,
                     stdin_ready=mode == "ready")
        yield dict(cpu=cpu, round=i, case=name, label=label, mode=mode,
                   startup=start, timings=dict(source=source))


class Contract(unittest.TestCase):
    def test_both_arms_keep_the_prior_schedule(self):
        sequence = list(paired())
        self.assertEqual(len(sequence), 6120)
        for mode in MODES:
            self.assertEqual([r[:4] for r in sequence if r[4] == mode], list(schedule()))
        first = [r[4] for r in sequence[::30]]
        self.assertEqual(first, list(MODES)*51 + list(reversed(MODES))*51)

    def test_independent_startup_guards(self):
        arm = [row for row in rows() if row["mode"] == "ready"]
        for row in arm:
            if row["label"] == "fast":
                row["startup"].update(write=25, to_first=100, to_reply=105)
        # +5% for the complete reply, but strictly above 5% for the first byte.
        results = startup(arm)
        self.assertEqual(len(results["risks"]), 10)
        self.assertEqual({item[2] for item in results["risks"]}, {"to_first"})

    def test_changing_endpoint_or_ready_marker_is_rejected(self):
        data = dict(samples=list(rows()))
        order(data)
        start = data["samples"][0]["startup"]
        for key, value in (("to_first", 96), ("to_reply", 99), ("stdin_ready", True),
                           ("write", 0), ("launch", 0)):
            data["samples"][0]["startup"] = start | {key: value}
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "invalid startup"):
                order(data)

    def test_extra_peak_records_and_diagnostics(self):
        with self.assertRaisesRegex(ValueError, "^program$"):
            review_controls(read(PRIOR / "controls.json.gz"))
        data = read(HERE / "controls.json.gz")
        self.assertEqual(sum(map(len, review_controls(data)["points"].values())), 25)
        data["controls"]["locks"]["image"]["forward"] = "accepted"
        with self.assertRaises(ValueError):
            review_controls(data)

    def test_neither_program_accepts_the_other_archive(self):
        for production, folder in ((False, HERE / "production"), (True, HERE)):
            with self.subTest(production=production), self.assertRaisesRegex(ValueError, "^program$"):
                review_controls(read(folder / "controls.json.gz"), production)
        checked = review_controls(read(HERE / "production/controls.json.gz"), True)
        self.assertEqual(sum(map(len, checked["points"].values())), 25)
        self.assertEqual(checked["risks"], [])
