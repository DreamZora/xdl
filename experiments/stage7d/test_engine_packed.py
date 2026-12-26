"""Negative controls for the four-trace, same-plan replay experiment."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import engine_packed as m


class PackedTest(unittest.TestCase):
    expected = dict(interpreter=b"a\ninterpreter\n", orc=b"a\norc\n")
    sha = "7"*64

    def raw(self, engine):
        native = int(engine == "orc")
        runs = [dict(reused=i > 0, init_ns=5, kernel_ns=2, convert_ns=native, check_ns=9,
                     encode_ns=2, write_ns=1, total_ns=25+i, encoded_bytes=len(self.expected[engine]))
                for i in range(m.REPEATS)]
        return dict(engine=engine, llvm="21.1.8", instrumented=False, samples=2, repeats=m.REPEATS,
                    nodes=3, build_ns=7, model_ns=11, decode_ns=8, prepare_ns=native, runs=runs,
                    **dict.fromkeys(m.JIT, native))

    def test_every_trace_and_its_completion_are_checked(self):
        raw = self.raw("orc")
        info = json.dumps(raw).encode() + b"\n"
        want = self.expected["orc"]
        traces = want * m.REPEATS
        with patch.object(m, "run", return_value=(traces, info, 200, 60)) as run:
            row = m.trial("probe", None, "orc", want)
            run.assert_called_once_with(["probe", "case.json", "checked.jsonl", "orc", "4"], None)
            self.assertEqual((row["elapsed_ns"], row["peak_kib"]), (200, 60))
        for out, err in [(traces[:-1], info), (traces + want, info),
                         (traces.replace(want, self.expected["interpreter"], 1), info),
                         (traces, json.dumps(raw | {"engine": "interpreter"}).encode()),
                         (traces, info.replace(b"false", b"0", 1)),
                         (traces, info + b"\n"), (traces, info[:-2] + b',"nodes": 3}\n')]:
            with (self.subTest(stdout=out, stderr=err),
                  patch.object(m, "run", return_value=(out, err, 200, 60)),
                  self.assertRaises(ValueError)):
                m.trial("probe", None, "orc", want)

    def test_jit_is_nested_in_first_init_and_pack_in_first_total(self):
        for engine, want in self.expected.items():
            row = self.raw(engine) | dict(case="counter", round=1, first=engine,
                                         vector_sha256=self.sha, elapsed_ns=200, peak_kib=60)
            args = (2, self.sha, len(want), 3, "21.1.8")
            checked = m.check(row, *args)
            self.assertEqual((checked["cold_ns"], checked["warm_ns"]), (25, 27))
            bad = 7 if engine == "orc" else 1
            for patch_row in (dict(repeats=2), dict(nodes=True), dict(samples=3), dict(peak_kib=0),
                              dict(prepare_ns=bad), dict(lower_ns=bad), dict(elapsed_ns=131),
                              dict(runs=row["runs"][:3]), dict(runs=row["runs"][::-1])):
                with self.subTest(change=patch_row), self.assertRaises(ValueError):
                    m.check(row | patch_row, *args)
            for change in (dict(reused=1), dict(kernel_ns=True), dict(write_ns=100),
                           dict(check_ns=0), dict(convert_ns=0 if engine == "orc" else 2),
                           dict(encoded_bytes=len(want)+2), dict(extra=0)):
                runs = [*row["runs"][:-1], row["runs"][-1] | change]
                with self.subTest(change=change), self.assertRaises(ValueError):
                    m.check(row | dict(runs=runs), *args)

    def test_archive_verifies_order_counts_and_identity(self):
        def inventory(cases, work, extended=False):
            (work / "case.json").write_text("{}")
            (work / "checked.jsonl").write_bytes(b"trace")
            yield "counter", 2, m.digest(work / "checked.jsonl"), self.expected, 0

        def invoke(command, work):
            engine = command[-2]
            return self.expected[engine] * m.REPEATS, json.dumps(self.raw(engine)), 200, 60

        with (TemporaryDirectory() as tmp, patch.object(m, "inventory", inventory),
              patch.object(m, "run", invoke), redirect_stdout(StringIO())):
            path = Path(tmp) / "packed.csv"
            m.measure(path, Path(__file__), m.ROUNDS)
            groups = m.summary(path)
            self.assertEqual([r["round"] for r in groups["counter", 2]["orc"]], list(range(1, 9)))
            with path.open() as file:
                rows = list(csv.DictReader(file))
            meta = json.loads(path.with_suffix(".json").read_text())

            def reject(data, **changes):
                with path.open("w", newline="") as file:
                    writer = csv.DictWriter(file, m.FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                manifest = meta | dict(csv_sha256=m.digest(path)) | changes
                path.with_suffix(".json").write_text(json.dumps(manifest))
                with self.assertRaises(ValueError):
                    m.validate(path)

            for data in (rows[:-1], rows[::-1], rows + rows[:1]):
                reject(data)
            for field, value in (("round", 2), ("first", "orc"), ("run2_reused", 0),
                                 ("run4_reused", 2), ("run2_total_ns", "26.0"),
                                 ("engine", "orc"), ("nodes", 5), ("llvm", "21.1.9")):
                reject([rows[0] | {field: value}, *rows[1:]])
            for change in (dict(cases={}), dict(csv_sha256="a"*64), dict(repeats=2),
                           dict(sources={}), dict(rounds=2), dict(short_only=True),
                           dict(instrumented=True), dict(probe="x")):
                reject(rows, **change)
