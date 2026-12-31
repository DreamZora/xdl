from hashlib import sha256
import json
from unittest import TestCase

from xumi_tools.project.manifest import encoded
from ..evidence import read_json
from ..ram_evidence import RAM_1_1_1
from ..stage46i import CASES, LINE, ROUTE
from ..stage46i.oracle import generate
from ..stage60ram import MODEL
from . import ARCHIVE_REVISION, HERE, accepted, injections
from .audit import compare, unpack


class Replay(TestCase):
    @classmethod
    def setUpClass(cls):
        data = read_json(RAM_1_1_1, "experiments/stage70soft/results.json")
        cls.cases = data["cases"]
        cls.model = data["model"]
        cls.rows = {c: generate(c) for c in CASES}

    def test_recorded_packages(self):
        original = read_json(ARCHIVE_REVISION, "experiments/stage70soft/results.json")
        current = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(current, read_json(RAM_1_1_1, "experiments/stage70soft/results.json"))
        for record, revision in ((original, ARCHIVE_REVISION), (current, RAM_1_1_1)):
            lock = read_json(revision, "experiments/stage54ram/results.json")["extensions"]
            for case in record["cases"].values():
                self.assertEqual(case["package"], lock["packages"]["ice40.ram"]["files"])
        self.assertEqual(original["cases"].keys(), self.cases.keys())
        for name, case in self.cases.items():
            for key in case.keys() - {"package"}:
                self.assertEqual(original["cases"][name][key], case[key], key)

    def test_reference(self):
        self.assertEqual(self.model, MODEL)
        for c in CASES:
            case = self.cases[c.name]
            rows, source = self.rows[c]
            self.assertEqual(case["source"], source)
            self.assertEqual(case["variants"]["normal"]["cells"]["SB_DFFE"], c.depth*c.width)
            normal = case["runs"]["normal"]
            commands = list(accepted(c, rows))
            self.assertEqual(len(commands), source["updates"])
            self.assertEqual(normal["check"]["enabled_bits"], sum(m.bit_count() for _, _, _, m in commands))
            self.assertEqual(normal["unknown_bits"], sum(c.width-r["after"][c.pin]["known"].bit_count()
                                                         for r in rows))
            self.assertEqual(normal["sweep"], [r["after"][c.pin]["value"] for r in rows[-8:][:c.depth]])
            self.assertEqual(normal["check"]["zero_masks"], 3 if c == LINE else 2)
            self.assertIn(str(len(rows)), normal["truncation"])

    def test_physical_writes(self):
        for c in CASES:
            case = self.cases[c.name]
            rows, _ = self.rows[c]
            commands = list(accepted(c, rows))
            ledger = dict(accepted=commands, observations={})
            for name, edits in injections(c).items():
                writes = {t: [a, d, m] for t, a, d, m in commands}
                writes.update(edits)
                actual = [[t, *writes[t]] for t in sorted(writes) if writes[t] and writes[t][2]]
                ledger["observations"][name] = actual
                check = compare(c, len(rows), commands, actual, range(1, len(rows)+1))
                run = case["runs"][name]
                self.assertEqual(run["check"], check)
                self.assertEqual(check["differences"], len(edits))
                self.assertEqual(run["sweep"], case["runs"]["normal"]["sweep"])
                if edits:
                    self.assertEqual(check["first"]["event"], min(edits))
                else:
                    self.assertEqual(check["status"], "matched")
            self.assertEqual(case["ledger"], sha256(encoded(ledger)).hexdigest())

    def test_hidden_states(self):
        for c in CASES:
            runs = self.cases[c.name]["runs"]
            for name in ("repeat", "extra_lane"):
                self.assertIsNone(runs[name]["first_state"])
                self.assertIsNone(runs[name]["first_error"])
                self.assertEqual(runs[name]["check"]["status"], "failed")
            self.assertEqual(runs["swap_mask"]["check"]["first"]["missing"], 1)
            self.assertEqual(runs["swap_mask"]["check"]["first"]["extra"], 2)
            self.assertEqual(runs["swap_data"]["check"]["first"]["wrong_data"], 17)
            self.assertEqual(runs["late"]["first_error"]["event"], 4)
            self.assertEqual(runs["reset_write"]["first_error"]["event"], 9)
            self.assertEqual(runs["drop"]["first_error"]["event"], 9)
        self.assertEqual(self.cases[LINE.name]["runs"]["zero_mask"]["first_error"]["event"], 53)
        hidden = self.cases[ROUTE.name]["runs"]["zero_mask"]
        self.assertIsNone(hidden["first_error"])
        self.assertEqual(hidden["first_state"], 275)
        self.assertEqual(hidden["changed_states"], 2)

    def test_policy_changes_only_reads(self):
        for c in CASES:
            case = self.cases[c.name]
            run = case["runs"]["policy"]
            self.assertEqual(case["variants"]["policy"]["first"][0], 3)
            self.assertEqual(run["first_error"]["event"], 11 if c == LINE else 3)
            self.assertIsNone(run["first_state"])
            self.assertEqual(run["check"], case["runs"]["normal"]["check"])

    def test_probe_integrity(self):
        self.assertEqual(unpack(LINE, 8, "00030000000000", "00050000000000"), [[8, 5, 5, 3]])
        with self.assertRaisesRegex(ValueError, "incomplete probes"):
            unpack(LINE, 3, "0", "0")
        with self.assertRaisesRegex(ValueError, "unknown probes"):
            unpack(ROUTE, 4, "x"*15, "0"*15)
        with self.assertRaisesRegex(ValueError, "observation calendar"):
            compare(LINE, 3, [[1, 1, 1, 1]], [[1, 1, 1, 1]], [1, 2])
