"""Verify workload, clock rank, natural outputs and corruption checks without EDA tools."""
from hashlib import sha256
import json
from unittest import TestCase

from ..evidence import read_json
from ..stage66replay import ARCHIVE_REVISION, bits, stimulus
from . import CASES, HERE, OUTPUTS, canonical, decode, ledger
from .device import monitor


class HardWrites(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.previous = read_json(ARCHIVE_REVISION, "experiments/stage66replay/results.json")
        cls.rows, cls.reference = stimulus()
        cls.book, cls.commands = ledger(cls.rows)
        cls.runs = cls.report["runs"]

    def test_physical_inputs(self):
        images = self.previous["images"]["seed41"]["nominal"]["files"]
        files = self.report["files"]
        for name, expected in images.items():
            self.assertEqual(files[name], expected)
        self.assertEqual(files["model"], self.previous["tools"]["model"])
        self.assertEqual(files["normal.v"], files["compiled.v"])
        self.assertEqual(len({files[k+".v"] for k in CASES}), 4)
        self.assertEqual(files["monitor.v"], sha256(monitor().encode()).hexdigest())
        self.assertEqual(self.report["reference"], self.reference)
        self.assertEqual(self.book["input_sha256"], self.report["input_sha256"])

    def test_ordered_commands(self):
        self.assertEqual(self.report["accepted_sha256"], sha256(canonical(self.book["accepted"])).hexdigest())
        self.assertEqual(self.book["accepted"][4], [390, 255, 23163])
        self.assertEqual(self.commands["normal"][398], [255, 23163])
        self.assertTrue(self.rows[397]["inputs"]["rx_rst"])
        self.assertNotIn(398, self.commands["drop"])
        self.assertEqual(self.commands["reset"][346], [255, 3117])
        self.assertEqual(self.commands["repeat"][86], self.commands["normal"][82])
        runs = {}
        for name in CASES:
            run = dict(self.runs[name])
            writes = [[event, *value] for event, value in sorted(self.commands[name].items())]
            self.assertEqual(run.pop("write_count"), len(writes))
            self.assertEqual(run.pop("writes_sha256"), sha256(canonical(writes)).hexdigest())
            runs[name] = dict(run, writes=writes)
        self.assertEqual(self.report["ledger"], sha256(canonical(dict(self.book, runs=runs))).hexdigest())

    def test_all_nominal_pins(self):
        outputs = sha256()
        cold = self.previous["nominal"]["cold"]
        for i, row in enumerate(self.rows):
            pins = (cold[i]["pins"] if i < len(cold)
                    else "".join(bits(row["expect"][k], width) for k, width in OUTPUTS.items()))
            outputs.update((pins+"\n").encode())
        self.assertEqual(outputs.hexdigest(), self.runs["normal"]["outputs_sha256"])
        self.assertEqual(outputs.hexdigest(), self.runs["repeat"]["outputs_sha256"])
        self.assertNotEqual(outputs.hexdigest(), self.runs["reset"]["outputs_sha256"])
        self.assertNotEqual(outputs.hexdigest(), self.runs["drop"]["outputs_sha256"])

    def test_fault_boundaries(self):
        limits = dict(normal=(None, None, 0, 0), repeat=(86, None, 405, 0),
                      drop=(398, 402, 1, 48), reset=(346, 390, 1, 8))
        for name, (physical, visible, nw, no) in limits.items():
            run = self.runs[name]
            self.assertEqual((run["changed_writes"], run["changed_outputs"]), (nw, no))
            self.assertEqual(run["first_write"] and run["first_write"]["event"], physical)
            self.assertEqual(run["first_output"], visible)
            self.assertEqual((run["checked"], run["unknown"], run["read_count"]), (722286, 146, 2586))
        scan = [row["expect"]["observed"] for row in self.rows[-1024+1::4]]
        self.assertEqual(len(set(scan)), 256)
        digest = sha256(b"".join(v.to_bytes(2, "big") for v in scan)).hexdigest()
        self.assertEqual({v["sweep_sha256"] for v in self.runs.values()}, {digest})

    def test_lane_order_and_mask(self):
        write = dict(WE="1", WCLKE="1", MASK="0"*16, WADDR="00011111111", WDATA="0000000100000000")
        self.assertEqual(decode(write), [255, 2])
        self.assertIsNone(decode(dict(write, WCLKE="0")))
        for corrupt in (dict(WE="x"), dict(WCLKE="x"), dict(MASK="0"*15+"1"),
                        dict(WADDR="00100000000"), dict(WDATA="x"*16)):
            with self.assertRaises(ValueError):
                decode(write | corrupt)
