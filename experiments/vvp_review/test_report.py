"""The comparison is valid only for the same workload and measured limits."""
from copy import deepcopy
import json
import unittest

from .report import SAVED, check


class Archive(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(SAVED.read_bytes())

    def test_saved(self):
        check(self.data)

    def test_wrong_inputs_or_incomplete_replay(self):
        for key, replacement in [
            (("runs", "run128", "inputs", "sim"), "0"*64),
            (("runs", "run8", "sampled", "limits"), [134217728]),
            (("runs", "run8", "sampled", "samples"), 0),
            (("runs", "pipe8", "vvp_returncode"), -11),
            (("runs", "pipe8", "stdout"), "PASS 10745"),
            (("runs", "capture8", "process", "signal"), 11),
            (("runs", "capture8", "process", "dependency_errors"), ["system.vpi"]),
            (("vpi", "system.vpi"), None),
        ]:
            with self.subTest(key=key):
                edited = deepcopy(self.data)
                current = edited
                for part in key[:-1]:
                    current = current[part]
                current[key[-1]] = replacement
                with self.assertRaises(ValueError):
                    check(edited)
