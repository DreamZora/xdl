from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...baselines.runner import FORMATS, ROOT, interface, vectors_text
from .. import targets
from . import A, B, Access, FIRST, MAP, SOURCES, VECTORS, rows, schedule
from .__main__ import coverage, faults


class Timeline(unittest.TestCase):
    def test_frozen(self):
        trace = list(rows())
        vectors = vectors_text(interface(targets, trace))
        self.assertEqual(sha256(vectors.encode()).hexdigest(), VECTORS)
        for n, phase, pin, want, got in FIRST.values():
            self.assertEqual(trace[n-1][1 if phase == "after" else 2][pin], want)
            self.assertNotEqual(want, got)

    def test_overlap(self):
        trace = list(rows())
        self.assertEqual([row[0]["haddr"] for row in trace[3:6]], [A, B, A])
        self.assertEqual([row[0]["hprot"] for row in trace[3:6]], [2, 2, 2])
        self.assertEqual([row[2]["hrdata"] for row in trace[4:7]],
                         [0x11223344, 0x55667788, 0x11223344])
        self.assertEqual(trace[7][0], trace[8][0])
        self.assertEqual(trace[8][0], trace[9][0])
        self.assertEqual([row[2]["hready"] for row in trace[7:10]], [0, 0, 1])
        self.assertEqual([row[1]["writes1"] for row in trace[7:10]], [1, 1, 2])
        self.assertEqual([row[2]["hresp"] for row in trace[17:21]], [0, 0, 1, 1])
        self.assertEqual([row[0]["htrans"] for row in trace[19:22]], [2, 0, 2])

    def test_address_acceptance_and_hold(self):
        previous = None
        held = None
        for slot, (pins, after, before) in zip(schedule(), rows(), strict=True):
            self.assertIs(slot.owner, previous)
            if slot.reset:
                previous = held = None
                self.assertEqual(after, dict.fromkeys(after, 0) | {"hready": 1})
                continue
            if held is not None:
                self.assertEqual(pins, held)
            held = pins if not (before["hready"] or before["hresp"]) else None
            if before["hready"]:
                previous = slot.request
        self.assertIsNone(previous)

    def test_target_windows(self):
        self.assertEqual((A, B), (0x1000, 0x1400))
        for address, (target, _, _) in MAP.items():
            self.assertEqual(address & ~0x3ff, (A, B)[target])
        self.assertEqual(Access(A+4).route, (None, 0, False))
        self.assertEqual(Access(B+1020).route, (None, 0, False))

    def test_complete_lanes(self):
        seen = {(s.owner.route[0], s.owner.size, s.owner.address % 4, s.owner.data is not None)
                for s in schedule() if s.response == "okay" and not s.reset}
        self.assertEqual(seen, {(target, size, lane, write) for target in (0, 1)
                                for size in range(3) for lane in range(0, 4, 1 << size)
                                for write in (False, True)})
        for args in [(A+1,), (B+1, 1), (A, 3), (B, 0, None, True), (A, 2, 0, True)]:
            with self.assertRaises(ValueError):
                Access(*args)

    def test_synchronous_cancellation(self):
        trace = list(rows())
        self.assertEqual([i for i, (pins, _, _) in enumerate(trace, 1) if pins["rst"]],
                         [1, 189, 197, 205])
        self.assertEqual(trace[196][2]["hready"], 0)
        self.assertEqual(trace[204][2]["hresp"], 1)
        for row in (188, 196, 204):
            self.assertEqual(trace[row][1], dict.fromkeys(trace[row][1], 0) | {"hready": 1})
            self.assertEqual(trace[row+1][2], trace[row][1])

    def test_archive(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(report["coverage"], coverage())
        self.assertEqual(report["coverage"]["accepted"], 116)
        self.assertEqual(report["coverage"]["completed"], 113)
        self.assertEqual(report["coverage"]["cross_modes"], dict(WW=1, WR=17, RR=36, RW=16))
        self.assertEqual(report["vectors_sha256"], VECTORS)
        self.assertEqual(report["engines"], ["interpreter", "orc"])
        self.assertEqual(report["mapping"]["sources"],
                         {Path(p).name: sha256((ROOT / p).read_bytes()).hexdigest() for p in SOURCES})
        self.assertEqual(report["mapping"]["state_bits"], 91)
        self.assertEqual(set(report["faults"]), set(FIRST))
        for name, (file, src, _, first) in faults().items():
            archived = report["faults"][name]
            text = (ROOT / "examples" / "ahb" / file).read_text()
            self.assertEqual(text.count(src), 1)
            self.assertEqual(archived["line"], text[:text.index(src)].count("\n")+1)
            self.assertEqual(archived["first_difference"], list(first))
        for entry in [report, *report["faults"].values()]:
            self.assertEqual(set(entry["hardware"]), set(FORMATS))
            for output in entry["hardware"].values():
                self.assertEqual(len(output["sha256"]), 64)
                if entry is report:
                    self.assertEqual(output["flops"], 91)
