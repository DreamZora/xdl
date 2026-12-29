"""Faults on copies of the actual private candidate evidence, not new executions."""
from copy import deepcopy
import json
import unittest

from .__main__ import RECEIPT
from .verify import check_coverage


class ReceiptCoverage(unittest.TestCase):
    def test_missing_command_even_after_recount(self):
        record = json.loads(RECEIPT.read_bytes())
        check_coverage(record)
        run = record["isolation"]
        commands = run["transcript"]
        run["transcript"] = [c for c in commands if not (
            c["args"][:1] == ["examples/std/conveyor.xdl"] and c["args"][-1] == "gates")]
        run["commands"] = len(run["transcript"])
        self.assertEqual(run["commands"], len(commands) - 1)
        with self.assertRaisesRegex(ValueError, "conveyor"):
            check_coverage(record)

    def test_missing_or_mixed_evidence(self):
        original = json.loads(RECEIPT.read_bytes())
        for reason, mutate in (
            ("isolation transcript", lambda r: r["isolation"].update(commands=1)),
            ("build/relink", lambda r: r["relink"].update(compiler="other")),
            ("readout", lambda r: r["isolation"]["hardware"]["readout"]["synthesized"].pop()),
            ("migration evidence", lambda r: r["migration"].update(restored=False)),
            ("migration evidence", lambda r: r["migration"]["downgrade"].pop("locked-hot")),
        ):
            with self.subTest(reason=reason):
                changed = deepcopy(original)
                mutate(changed)
                with self.assertRaisesRegex(ValueError, reason):
                    check_coverage(changed)
