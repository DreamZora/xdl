"""Check the sample calendar and archived physical evidence without EDA tools."""
from hashlib import sha256
import json
import unittest

from xumi_tools.extensions import resolve
from xumi_tools.project.manifest import digest, encoded
from ..evidence import read_json, snapshot
from ..ram_evidence import RAM_1_0_0, RAM_1_1_0, RAM_1_1_1
from ..stage60ram import MODEL
from ..stage64flow import reference
from . import DUT, HERE, WARMUP, encode, vectors
from .__main__ import CELLS, LINKS, ROOT, contract


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.counts = vectors()
        cls.report = read_json(RAM_1_1_1, "experiments/stage64ram/results.json")

    def test_recorded_locks_and_maps(self):
        # The lock stores a repository-relative root, unlike the relocated 54d lock.
        for revision in (RAM_1_0_0, RAM_1_1_0, RAM_1_1_1):
            old = read_json(revision, "experiments/stage64ram/results.json")
            source = snapshot(revision, "extensions/ice40/ram", *old["inputs"])
            with self.subTest(revision=revision), source as tree:
                lock = resolve(["extensions/ice40/ram"], base=tree).lock()
                self.assertEqual(sha256(encoded(lock)).hexdigest(), old["packages"]["ram"])
                self.assertEqual({name: digest(tree/name) for name in old["inputs"]}, old["inputs"])
                self.assertEqual(old["packages"]["sg13g2"], self.report["packages"]["sg13g2"])
                for key in self.report.keys() - {"packages", "compiler_sha256"}:
                    self.assertEqual(old[key], self.report[key], key)

    def test_reproducible(self):
        self.assertEqual(json.loads((HERE / "results.json").read_bytes()), self.report)
        for name, expected in self.report["inputs"].items():
            self.assertEqual(digest(ROOT/name), expected)
        self.assertEqual(self.counts, self.report["counts"])
        self.assertEqual(self.report["model"], MODEL)
        for name, skip in (("logical", 0), ("vectors", WARMUP)):
            data = encode(self.rows, warmup=skip)
            self.assertEqual(sha256(data.encode()).hexdigest(), self.report[name])
        self.assertEqual(self.report["interpreter"],
                         dict(engine="interpreter", events=21248, checked=21248, status="ok"))

    def test_original_sequence_and_stops(self):
        base, _ = reference()
        self.assertEqual(len(base), 13052)
        for row, (inputs, outputs) in zip(self.rows[:len(base)], base, strict=True):
            self.assertEqual({k: row["inputs"][k] for k in DUT.inputs}, inputs)
            self.assertEqual({k: row["expect"][k] for k in DUT.outputs}, outputs)
        for a, b in zip(self.rows, self.rows[1:]):
            if a["inputs"]["rx_clk"] or not b["inputs"]["rx_clk"]:
                for port in ("cursor", "observed"):
                    self.assertEqual(a["expect"][port], b["expect"][port])
        self.assertEqual(self.counts["stopped_write_requests"], 398)
        self.assertEqual(self.counts["collisions"], 149)

    def test_reset_masks_write_and_retains_old_word(self):
        self.assertEqual(self.counts["reset_write_requests"], 1)
        # Event 338 tries to replace address 255 under reset. Event 390 both
        # reads and replaces this same word. Only the pre-reset data is legal.
        reset, observed = self.rows[337], self.rows[389]
        self.assertTrue(reset["inputs"]["rx_rst"] and reset["inputs"]["take"])
        self.assertEqual(self.rows[336]["expect"]["pending"], 1)
        self.assertEqual(self.rows[336]["expect"]["cursor"], 255)
        self.assertEqual(reset["inputs"]["sample"], 3117)
        self.assertEqual(reset["expect"]["observed"], 0)
        self.assertEqual(observed["inputs"]["address"], 255)
        self.assertEqual(observed["inputs"]["sample"], 23163)
        self.assertEqual(observed["expect"]["observed"], 33959)
        self.assertEqual(observed["expect"]["cursor"], 0)

    def test_full_sweep(self):
        written = {}
        for start in range(13052, 13052+256*28, 28):
            before, capture = self.rows[start+16:start+18]
            self.assertEqual(before["expect"]["pending"], 1)
            written[before["expect"]["cursor"]] = capture["inputs"]["sample"]
        self.assertEqual(sorted(written), list(range(256)))
        self.assertEqual(len(set(written.values())), 256)
        self.assertEqual(self.rows[-1027]["inputs"]["rx_rst"], 1)
        for address, row in enumerate(self.rows[-1023::4]):
            self.assertEqual(row["inputs"]["tx_clk"], 0)
            self.assertEqual(row["inputs"]["address"], address)
            self.assertEqual(row["expect"]["observed"], written[address])

    def test_maps_and_missing_timing(self):
        maps = self.report["maps"]
        self.assertEqual(maps["rtlil"]["artifacts"]["ir.json"], maps["gates"]["artifacts"]["ir.json"])
        for kind, cells in CELLS.items():
            row = maps[kind]
            plan = json.dumps(contract(kind, len(self.rows)), sort_keys=True) + "\n"
            self.assertEqual(row["contract"], sha256(plan.encode()).hexdigest())
            self.assertEqual(row["cells"], cells)
            self.assertEqual(row["checked"], 21243)
            self.assertEqual(row["clocks"], dict(rx_clk=dict(checked=3088, edge="rising"),
                                                 tx_clk=dict(checked=3022, edge="rising")))
            self.assertEqual(row["status"], "passed")
            self.assertEqual(row["timing"], "not_run")
        self.assertEqual(maps["rtlil"]["pins"], dict(checked=11, mismatches=[], status="passed"))
        self.assertEqual(maps["gates"]["pins"]["status"], "not_run")
        fault = maps["rtlil"]["fault"]
        self.assertEqual(fault["pins"]["mismatches"], LINKS[3:5])
        self.assertEqual(fault["first"], dict(port="observed", event=146, actual="x"*16,
                                            expected=format(self.rows[145]["expect"]["observed"], "016b")))
        self.assertEqual(fault["mismatches"], 8836)
        timing = self.report["timing"]
        self.assertEqual(timing["sta"], "not_run")
        self.assertEqual(timing["resets"]["rx_rst"]["clocked_memories"], 1)
        self.assertEqual(timing["wrong_clock"], "E_TIMING_TARGET")
        self.assertEqual(timing["sg13g2"]["error"], "E_UNMODELED: BufferedMeter: memory timing arcs")
