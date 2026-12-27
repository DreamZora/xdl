"""The allocator comparison needs true execution, not only two passing exit codes."""
from copy import deepcopy
import json
import unittest

from .report import HERE, SAVED, check, full_output


class Archive(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE/"results.json").read_bytes())

    def test_full_archive(self):
        check(self.report)
        reference = json.loads(SAVED.read_bytes())
        self.assertEqual(self.report["frozen"], reference["frozen"])

    def test_reject_different_or_partial_execution(self):
        for keys, value in [
            (("build", "variants", "ordinary", "pool_symbol"), True),
            (("runs", "control", "full", "process", "signal"), 11),
            (("runs", "ordinary", "full", "observed", "generic_pool"), 4096),
            (("runs", "ordinary", "full", "observed", "other events"), 0),
            (("runs", "ordinary", "full", "observed", "marker"), "PASS 10745"),
            (("runs", "ordinary", "full", "vpi", "system.vpi"), "0"*64),
            (("runs", "ordinary", "full", "inputs", "sim"), "0"*64),
            (("runs", "control", "first_bit", "observed"), "PASS 10746"),
            (("runs", "control", "four", "observed", 2), "x z"),
            (("runs", "ordinary", "swapped", "observed", 3), "z z"),
        ]:
            with self.subTest(path=keys):
                changed = deepcopy(self.report)
                cursor = changed
                for key in keys[:-1]:
                    cursor = cursor[key]
                cursor[keys[-1]] = value
                with self.assertRaises(ValueError):
                    check(changed)

    def test_marker_is_unique_and_requires_event_counts(self):
        for output in ("", "PASS 10746", "PASS 10745", "FAIL 1 after\nPASS 10746"):
            with self.subTest(output=output), self.assertRaises(ValueError):
                full_output(output)
