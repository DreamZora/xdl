"""Keep paired ORC timing boundaries, execution order and archived checks reproducible."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import orc_measure as m


class OrcMeasurements(unittest.TestCase):
    def test_cold_replay_and_prepared_boundaries(self):
        row = dict.fromkeys(m.SEGMENTS, 1)
        row.update(build_ns=10, model_ns=20, decode_ns=30, orc_ns=100,
                   prepare_ns=5, repeat_ns=7, **dict.fromkeys(m.JIT, 20))
        self.assertEqual(m.totals(row), dict(
            interpreter_total_ns=64, orc_total_ns=169,
            interpreter_replay_ns=34, orc_replay_ns=46,
            interpreter_decoded_ns=4, orc_packed_ns=11))

    def test_checked_trailer_replaces_independent_cli_completion(self):
        case = m.workloads()[0]
        rust = b"rows\n" + m.completion("interpreter", 12)
        want = b'rows\n{"checked":12,"engine":"orc","samples":12,"status":"ok"}\n'
        with patch.object(m, "prepare", return_value=(12, rust, None, "sha")):
            ref, actual = m.reference(case, None)
        self.assertEqual(actual, want)
        self.assertEqual(ref["orc_encoded_bytes"], len(want))
        self.assertEqual(ref["encoded_bytes"], len(want) + 8)
        with patch.object(m, "prepare", return_value=(12, rust[:-1], None, "sha")):
            with self.assertRaisesRegex(ValueError, "completion"):
                m.reference(case, None)

    def test_each_trial_starts_one_uninstrumented_probe(self):
        raw = dict.fromkeys(m.METRICS, 1)
        raw.update(first="orc", llvm="21.1.8", instrumented=False)
        data = json.dumps(raw)
        with patch.object(m, "run", return_value=(data, b"", 999, 888)) as run:
            result = m.trial("probe", None, "orc")
            run.assert_called_once_with(["probe", "case.json", "checked.jsonl", "--reverse"], None)
            self.assertEqual((result["elapsed_ns"], result["peak_kib"]), (999, 888))
        for text, err in [(data, b"warning"), (data + "\n\n", b""),
                          (data[:-1] + ', "nodes": 2}', b""),
                          (json.dumps(raw | {"instrumented": 0}), b""),
                          (json.dumps(raw | {"instrumented": True}), b""),
                          (json.dumps(raw | {"extra": 1}), b"")]:
            with (self.subTest(text=text, err=err),
                  patch.object(m, "run", return_value=(text, err, 999, 888)),
                  self.assertRaises(ValueError)):
                m.trial("probe", None, "orc")

    def test_probe_accounting_checks_types_and_both_output_sizes(self):
        ref = dict(samples=5, vector_sha256="a"*64, encoded_bytes=100, orc_encoded_bytes=92)
        row = dict.fromkeys(m.NUMERIC, 1)
        row.update(case="example", round=1, first="interpreter", llvm="21.1.8", orc_ns=4,
                   elapsed_ns=1000, **ref)
        m.validate(row, ref, row["first"], row["llvm"], None)
        for field, bad in [("first_ns", True), ("reuse_ns", 1.0), ("orc_ns", 3),
                           ("repeat_ns", 0), ("elapsed_ns", 10), ("peak_kib", -1),
                           ("encoded_bytes", 92), ("orc_encoded_bytes", 100)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                m.validate(row | {field: bad}, ref, row["first"], row["llvm"], None)

    def test_archive_rejects_tampering_uneven_order_and_incomplete_replays(self):
        cases = m.workloads() + m.workloads("extended")
        refs = {name: dict(samples=n, vector_sha256=sha, encoded_bytes=99, orc_encoded_bytes=91)
                for name, (n, sha) in m.CASES.items()}
        meta = dict(rounds=10, cpus=[6], kernel="linux", processor="cpu", python="3.11",
                    time="GNU", time_sha256="c"*64, version="xumi 0.1", llvm="21.1.8",
                    instrumented=False, compiler="a"*64, probe="b"*64,
                    sources=m.sources(cases), cases=refs)
        rows = []
        for i, case in enumerate(cases):
            for r in range(10):
                row = dict.fromkeys(m.NUMERIC, 1)
                row.update(case=case.name, round=r+1, first=m.ENGINES[(i+r) % 2], llvm=meta["llvm"],
                           orc_ns=10, elapsed_ns=1000, **refs[case.name])
                rows.append(row)
        with TemporaryDirectory() as tmp, patch.object(m, "reference", lambda c, _: (refs[c.name], b"")):
            path = Path(tmp) / "replay.csv"

            def report(data, **changes):
                with path.open("w", newline="") as f:
                    writer = csv.DictWriter(f, m.FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                manifest = meta | {"csv_sha256": m.digest(path)} | changes
                path.with_suffix(".json").write_text(json.dumps(manifest))
                with redirect_stdout(StringIO()) as output:
                    groups = m.summary(path)
                return groups, output.getvalue()

            groups, text = report(rows)
            self.assertEqual(list(groups), list(m.CASES))
            self.assertEqual([r["round"] for r in groups["counter"]], list(range(1, 11)))
            self.assertEqual(groups["adder65"][0]["orc_total_ns"], 18)
            self.assertEqual(text.count("+157.1%"), 10)
            for bad in [rows[:-1], rows[::-1], [*rows, rows[0]], [rows[0], *rows]]:
                with self.assertRaises(ValueError):
                    report(bad)
            for key, bad in [("first", "interpreter"), ("nodes", 3), ("llvm", "21.1.9"),
                             ("samples", 123), ("vector_sha256", "a"*64), ("decode_ns", "1.0")]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    report([rows[0], rows[1] | {key: bad}, *rows[2:]])
            for changes in [dict(csv_sha256="0"*64), dict(sources={}), dict(probe="missing"),
                            dict(rounds=2), dict(rounds=11), dict(instrumented=True),
                            dict(cases=refs | {"counter": refs["adder65"]})]:
                with self.subTest(keys=list(changes)), self.assertRaises(ValueError):
                    report(rows, **changes)
