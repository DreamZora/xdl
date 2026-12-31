"""Offline cross-checks against the frozen 60 and 68 records and independent arrays."""
from hashlib import sha256
import json
from unittest import TestCase

from xumi_tools.project.manifest import digest
from ..ram_evidence import approved_package
from ..stage60ram import MODEL
from . import CASES, HERE, check_forward, checksum, reference_report, schedule
from .physical import drive


class Capture(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.prior = reference_report("stage60ram")
        cls.workload, cls.calendar, cls.accepted, cls.proof = schedule()
        cls.forward = cls.report["forward"]
        cls.runs = cls.forward["runs"]

    def test_unmodified_source(self):
        self.assertEqual(self.forward["events"], self.prior["inputs"]["events.jsonl"])
        self.assertEqual(self.forward["mapped"], self.prior["artifacts"]["mapped.v"])
        self.assertEqual(self.forward["mapped"], self.runs["normal"]["files"]["ram.v"])
        self.assertEqual(self.forward["model"], MODEL)
        self.assertEqual(self.forward["monitor"], digest(HERE/"monitor.sv"))
        self.assertEqual(self.forward["masks"], self.proof)
        self.assertEqual(set(self.runs), set(CASES))
        for name, report in self.runs.items():
            data = "".join(drive(self.workload, name)).encode()
            self.assertEqual(report["files"]["drive.txt"], sha256(data).hexdigest())

    def test_identity_and_behavior_are_independent(self):
        keys = ("counts", "cycles", "events", "artifacts", "inputs", "interpreter", "files")
        evidence = {k: self.prior[k] for k in keys}
        with self.assertRaisesRegex(ValueError, "different RAM package"):
            check_forward(evidence)
        evidence["files"] = approved_package()["files"]
        self.assertEqual(check_forward(evidence), self.prior["cases"]["MASK"])
        del evidence["inputs"]
        with self.assertRaisesRegex(ValueError, "changed stage 60"):
            check_forward(evidence)

    def test_commands(self):
        run = self.runs["normal"]
        nominal = run["check"]
        self.assertEqual(nominal["status"], "matched")
        self.assertEqual((nominal["observed"], nominal["enabled_bits"]), (4419, 8744))
        self.assertEqual(nominal["enabled_bits"], sum(r[3].bit_count() for r in self.accepted))
        self.assertEqual(run["counts"]["preserved_bits"] + nominal["observed_bits"], len(self.calendar)*16)
        self.assertEqual(self.accepted[67], [980, 255, 6475, 65535])
        self.assertEqual(self.proof["canceled"][1][0], 983)
        self.assertEqual(run["counts"]["at_reset"], 1)
        self.assertEqual(run["counts"]["same_value"], 194)
        self.assertIn("expected 28637, got None", self.forward["truncated"])

    def test_external_aliases(self):
        expected = sha256()
        scan = []
        for phase, pins, before, after in self.workload:
            for output in (before, after, after):
                pair = output or dict(q=0, delayed=0)
                expected.update(f"{pair['q']:016b}{pair['delayed']:016b}\n".encode())
            if phase == "final":
                scan.append([pins["raddr"], after["q"]])
        self.assertEqual({r["scan_sha256"] for r in self.runs.values()}, {checksum(scan)})
        unchanged = {k for k, r in self.runs.items() if r["outputs_sha256"] == expected.hexdigest()}
        self.assertEqual(unchanged, {"normal", "repeat", "same_value"})
        self.assertEqual(len({self.runs[k]["writes_sha256"] for k in unchanged}), 3)

    def test_faults(self):
        faults = dict(late=(2528, 2531, 2), swap=(782, 785, 513), zero=(788, 1463, 1),
                      repeat=(2531, None, 1), drop=(983, 989, 1), same_value=(5, None, 1))
        for name, (command, visible, count) in faults.items():
            run = self.runs[name]
            self.assertEqual(run["check"]["first"]["event"], command)
            self.assertEqual(run["check"]["differences"], count)
            self.assertEqual((run["first_output"] or {}).get("event"), visible)
        swap = self.runs["swap"]
        self.assertEqual(swap["counts"]["output_errors"], self.prior["cases"]["MASK"]["mismatches"])
        self.assertEqual(swap["check"]["first"]["missing"], 256)
        self.assertEqual(swap["check"]["first"]["extra"], 1)

    def test_full_word_regression(self):
        previous = reference_report("stage68")["configurations"]
        self.assertEqual(set(previous), set(self.report["paired"]))
        for variant, cases in self.report["paired"].items():
            self.assertEqual(set(cases), set(previous[variant]["runs"]))
            for name, check in cases.items():
                self.assertEqual(check["enabled_bits"], 405*16)
                self.assertEqual(check["observed_bits"], check["observed"]*16)
                before = previous[variant]["runs"][name]
                for key in ("observed", "accepted", "latency", "differences", "status"):
                    self.assertEqual(check[key], before[key])
                self.assertEqual((check["first"] or {}).get("event"), (before["first"] or {}).get("event"))
