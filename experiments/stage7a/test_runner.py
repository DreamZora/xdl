import unittest
from types import SimpleNamespace

from .runner import FAULT, check_fault, check_hierarchy, check_ports, hierarchy, pairs


class TestRunner(unittest.TestCase):
    def test_wrong_instance_despite_right_specialization_counts(self):
        expected = hierarchy(None)
        modules = {k: {"instances": {n: {"definition": symbol} for n, symbol in calls.items()}}
                   for k, calls in expected.items()}
        check_hierarchy(modules, expected)
        calls = modules["Bank"]["instances"]
        calls["c0"], calls["c1"] = calls["c1"], calls["c0"]
        with self.assertRaises(ValueError):
            check_hierarchy(modules, expected)

    def test_missing_counter_in_yosys(self):
        expected = hierarchy(8)
        modules = {k: {"cells": {n: {"type": symbol} for n, symbol in calls.items()}}
                   for k, calls in expected.items()}
        check_hierarchy(modules, expected, netlist=True)
        modules["Lane$W$8"]["cells"].clear()
        with self.assertRaises(ValueError):
            check_hierarchy(modules, expected, netlist=True)

    def test_port_width(self):
        module = dict(ports=dict(q=dict(direction="output", bits=list(range(7)))))
        with self.assertRaises(ValueError):
            check_ports(module, {}, {"q": 8})

    def test_first_fault_requires_source_and_only_matched_prefix(self):
        case = list(pairs())[1].case
        # The source span belongs to the port token, even in a dotted expression.
        self.assertEqual(case.source.read_text().splitlines()[8][25:29], "data")
        first = '{"sample":1,"before":null,"after":{"a":0,"b":0}}\n'
        error = f"Pair.xdl:9:26: E_MISMATCH: {FAULT} inputs=" + '{"en_a":1,"en_b":0,"rst":0}'
        check_fault(SimpleNamespace(returncode=1, stdout=first, stderr=error), case)
        for stdout, stderr in ((first, error.replace("9:26", "10:26")), (first + first, error),
                               (first, error.replace("sample 2", "sample 3")),
                               (first, error.replace('"en_b":0', '"en_b":1'))):
            with self.assertRaises(ValueError):
                check_fault(SimpleNamespace(returncode=1, stdout=stdout, stderr=stderr), case)
