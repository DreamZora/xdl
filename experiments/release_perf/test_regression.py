from copy import deepcopy
import unittest
from unittest.mock import patch

from ..stage83legacy import read
from . import BASE, HERE, PINNED, verify_engines
from .delivery import REFERENCE, STEPS, deliver, verify
from .report import throughput


def one_delivery():
    systems = {}
    for name, expected in read(REFERENCE)["systems"].items():
        rows = {k: dict(reply=[0, "", ""], peak_kib=31+i, wall_ns=10+i) for i, k in enumerate(STEPS)}
        rows["verify"]["reply"] = expected["replies"]["netmap"]["verify"]
        systems[name] = dict(inputs=expected["inputs"], commands=rows,
                             outputs={k: expected["files"][k] for k in STEPS[:-1]})
    from ..stage74 import digest
    return dict(compiler=BASE, oracle=digest(REFERENCE), cpu=2, systems=systems)


class Integrity(unittest.TestCase):
    def test_orc_rejection_and_recovery_are_not_successful_jit(self):
        capture = read(HERE / "results/control.json.gz")
        self.assertEqual(capture["programs"], PINNED)
        data = capture["engines"]
        self.assertEqual(verify_engines(data), 229)
        data["narrow"]["llvm"]["long"] = data["narrow"]["fast"]["long"]
        with self.assertRaisesRegex(ValueError, "wrong engine"):
            verify_engines(data)
        data["limits"]["llvm"]["retry"] = False
        with self.assertRaisesRegex(ValueError, "boundaries"):
            verify_engines(data)

    def test_delivery_prepares_fresh_workspace_and_restores_affinity_on_error(self):
        with patch("os.sched_getaffinity", return_value={1, 2}), patch("os.sched_setaffinity") as bind, \
                patch("experiments.release_perf.delivery._materialize", side_effect=ValueError("missing inputs")):
            with self.assertRaisesRegex(ValueError, "missing inputs"):
                deliver(REFERENCE)
        bind.assert_called_with(0, {1, 2})

    def test_delivery_clock_sum_but_peak_max(self):
        sample = one_delivery()
        self.assertEqual(verify(sample, BASE)["n4b"], dict(wall_ns=75, peak_kib=36))
        for field, key in (("inputs", "x"), ("outputs", "netmap"), ("commands", "verify")):
            copy = deepcopy(sample)
            copy["systems"]["n4b"][field][key] = {}
            with self.assertRaises((KeyError, ValueError)):
                verify(copy, BASE)

    def test_false_success_or_missing_peak(self):
        for field, value in (("reply", [0, "", ""]), ("peak_kib", 0), ("wall_ns", True)):
            copy = one_delivery()
            copy["systems"]["r6c"]["commands"]["verify"][field] = value
            with self.assertRaisesRegex(ValueError, "wrong output"):
                verify(copy, BASE)

    def test_minimum_single_request_and_current_program(self):
        rows = [dict(cpu=cpu, case="mixed", timings={"again": {"wall": seconds * 10**9}}, label=label)
                for cpu, label, seconds in [(10, "base", 4), (12, "fast", 5), (10, "fast", 1), (10, "fast", 2)]]
        self.assertEqual(throughput(dict(samples=rows), "10", "mixed", "again"),
                         dict(minimum_rows_s=2048, median_rows_s=3072))
