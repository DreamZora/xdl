"""Protect the 7d.2b and 7d.2c probe pairing, accounting and raw measurement inventory."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import sampling as s
from .profile import arithmetic_mode, capture_mode


class Sampling(unittest.TestCase):
    def test_legacy_and_indexed_probes_cannot_be_mixed(self):
        slots = {"capture": "slots"}
        self.assertEqual(capture_mode({}, {}), "maps")
        self.assertEqual(capture_mode(slots, slots), "slots")
        for old, new in [({}, slots), (slots, {}), ({"capture": "other"},)*2]:
            with self.assertRaisesRegex(ValueError, "capture"):
                capture_mode(old, new)

    def test_instrumentation_never_supplies_throughput(self):
        order = []

        def ordinary(cmd, work):
            order.append(cmd[0])
            fields = dict(instrumented=False, samples=3, kernel_ns=24, nodes=9, encoded_bytes=10)
            return json.dumps(fields), b"", 9000, 800

        def instrumented(path, work, n, expected, flag):
            self.assertTrue(flag)
            order.append(path)
            return dict.fromkeys(s.PROFILE, 1) | dict(kernel_ns=99, nodes=9, encoded_bytes=10)

        with patch.object(s, "run", ordinary), patch.object(s, "probe", instrumented):
            results = s.pair({k: k for k in s.BINARIES}, s.BUILDS, None, 3, b"x"*10)
        self.assertEqual(order, ["baseline", "candidate", "candidate_profile", "baseline_profile"])
        for row in results.values():
            self.assertEqual((row["kernel_ns"], row["instrumented_ns"], row["peak_kib"]),
                             (24, 99, 800))

    def test_accounting_and_observation_contract(self):
        row = dict.fromkeys((*s.ORDINARY, *s.PROFILE), 1)
        row.update(case="test", build="candidate", capture="slots", samples=2,
                   instrumented_ns=4, peak_kib=100, settles=3)
        s.validate(row, True, 1)
        for field, bad in [("capture", "maps"), ("settles", 2), ("encoded_bytes", 2),
                           ("observe_ns", 0), ("instrumented_ns", 3), ("allocations", -1)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                s.validate(row | {field: bad}, True, 1)

    def test_arithmetic_must_match_across_probe_builds(self):
        self.assertEqual(arithmetic_mode({}, {}), "biguint")
        for name in ("u64", "u128", "biguint"):
            marker = {"arithmetic": name}
            self.assertEqual(arithmetic_mode(marker, marker), name)
            with self.assertRaisesRegex(ValueError, "arithmetic"):
                arithmetic_mode({}, marker)
        with self.assertRaisesRegex(ValueError, "arithmetic"):
            arithmetic_mode({"arithmetic": "fp"}, {"arithmetic": "fp"})
        raw = dict(instrumented=False, samples=3, kernel_ns=24, nodes=9, encoded_bytes=10,
                   capture="slots", arithmetic="u128")
        for detail in [dict(capture="slots"), dict(capture="slots", arithmetic="u64")]:
            with (patch.object(s, "run", return_value=(json.dumps(raw), b"", 9000, 800)),
                  patch.object(s, "probe", return_value=detail),
                  self.assertRaisesRegex(ValueError, "arithmetic")):
                s.pair({k: k for k in s.BINARIES}, s.BUILDS, None, 3, b"x"*10)

    def test_report_requires_all_rounds_and_matching_builds(self):
        cases = s.workloads() + s.workloads("extended")
        meta = dict(rounds=10, sources=s.sources(cases), encoded_bytes=dict.fromkeys(s.CASES, 99),
                    **dict.fromkeys(s.BINARIES, "a"*64))
        rows = []
        for i, case in enumerate(cases):
            n, sha = s.CASES[case.name]
            for r in range(10):
                for build, capture, kernel in [("baseline", "maps", 400), ("candidate", "slots", 300)]:
                    row = dict.fromkeys(s.FIELDS, 1)
                    row.update(case=case.name, round=r+1, first=s.BUILDS[(i+r) % 2], build=build,
                               samples=n, vector_sha256=sha, capture=capture, encoded_bytes=99,
                               kernel_ns=kernel, instrumented_ns=4, settles=2*n-1 if "rst" in case.inputs else n)
                    rows.append(row)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.csv"

            def report(data):
                with path.open("w", newline="") as f:
                    writer = csv.DictWriter(f, data[0].keys(), lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                meta["csv_sha256"] = s.digest(path)
                path.with_suffix(".json").write_text(json.dumps(meta))
                with redirect_stdout(StringIO()) as output:
                    s.summary(path)
                return output.getvalue()

            table = report(rows)
            self.assertEqual(table.count("-25.0%"), 10)
            self.assertIn(f"{1/s.CASES['fifo2'][0]:.6f}", table)
            path.write_text("")
            with self.assertRaisesRegex(ValueError, "digest"):
                s.summary(path)
            for bad in [rows[:-1], rows[20:], [rows[0], *rows[:-1]],
                        [rows[0] | {"first": "candidate"}, *rows[1:]],
                        [rows[0] | {"nodes": 3}, *rows[1:]]]:
                with self.assertRaises(ValueError):
                    report(bad)

            meta["arithmetic"] = True
            with self.assertRaisesRegex(ValueError, "arithmetic column"):
                report(rows)
            for row in rows:
                row["capture"] = "slots"
                row["arithmetic"] = ("biguint" if row["build"] == "baseline" else
                                     "u128" if row["case"] == "adder65" else "u64")
                row["settle_ns"] = 2_000_000
                row["instrumented_ns"] = row["settle_ns"] + 3
            table = report(rows)
            self.assertEqual(table.count("biguint / u64"), 9)
            self.assertEqual(table.count("biguint / u128"), 1)
            self.assertEqual(table.count("2.000 / 2.000"), 10)
            for i, change in [(0, {"capture": "maps"}), (0, {"arithmetic": "u64"}),
                              (1, {"arithmetic": "biguint"}), (3, {"arithmetic": "u128"})]:
                with self.subTest(i=i, change=change), self.assertRaises(ValueError):
                    report([*rows[:i], rows[i] | change, *rows[i+1:]])

            meta["overall"] = True
            with self.assertRaises(ValueError):
                report(rows)
            for row in rows:
                if row["build"] == "baseline":
                    row["capture"] = "maps"
            self.assertEqual(report(rows).count("-25.0%"), 10)
            with self.assertRaises(ValueError):
                report([rows[0], rows[1] | {"capture": "maps"}, *rows[2:]])
            meta["arithmetic"] = False
            with self.assertRaises(ValueError):
                report(rows)
