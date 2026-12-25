"""Guard equal transfer contracts and keep partial runs out of formal results."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from .cases import workloads
from .measure import digest
from .profile import transfer
from .transport import CASES, FIELDS, MODES, commands, schedule, summary


class Transport(unittest.TestCase):
    def test_modes_and_counterbalancing(self):
        case = workloads("extended")[0]
        cmds = commands(case, "old", "new", 256)
        self.assertEqual(cmds["baseline"], case.args("old") + ["--sim", "inputs.jsonl"])
        self.assertEqual(cmds["default"], ["new", *cmds["baseline"][1:]])
        self.assertEqual(cmds["batch"], cmds["default"] + ["--batch-size", "256"])
        orders = [list(schedule(1, r)) for r in range(6)]
        self.assertEqual(len({tuple(mode for mode, _ in order) for order in orders}), 6)
        for mode in MODES:
            self.assertEqual(sum(dict(order)[mode] for order in orders), 3)

    def test_both_sinks_detect_missing_completion(self):
        with TemporaryDirectory() as tmp:
            cmd = [sys.executable, "-c", "print('one')"]
            for pipe in (True, False):
                with self.assertRaisesRegex(ValueError, "record 2"):
                    transfer(cmd, Path(tmp), b"one\nend\n", pipe)

    def test_summary_checks_rounds_order_and_source_csv(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "transport.csv"
            with path.open("w", newline="") as f:
                writer = csv.writer(f, lineterminator="\n")
                writer.writerow(FIELDS)
                for i, (case, (n, sha)) in enumerate(CASES.items()):
                    for r in range(7):
                        for pos, (mode, pipe) in enumerate(schedule(i, r), 1):
                            t = dict(baseline=20, default=10, batch=5)[mode]
                            writer.writerow([case, r+1, pos, mode, "pipe" if pipe else "file",
                                             n, sha, 1234, t*1000, t*2000])
            meta = dict(rounds=7, batch_size=256, inputs=dict.fromkeys(CASES),
                        peak_kib=dict.fromkeys(CASES, dict.fromkeys(MODES, 2048)))

            def save():
                meta["csv_sha256"] = digest(path)
                path.with_suffix(".json").write_text(json.dumps(meta))

            save()
            with redirect_stdout(StringIO()) as out:
                summary(path)
            self.assertEqual(out.getvalue().count("-50.0%"), 4*len(CASES))
            original = path.read_text()
            path.write_text(original.replace("baseline,pipe", "baseline,file", 1))
            with self.assertRaisesRegex(ValueError, "mismatched"):
                summary(path)
            save()
            with self.assertRaisesRegex(ValueError, "schedule"):
                summary(path)
            path.write_text(original[:original.rfind("\n", 0, -1)+1])
            save()
            with self.assertRaisesRegex(ValueError, "incomplete"):
                summary(path)
