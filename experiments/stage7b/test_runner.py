import unittest

from .oracle import A, CASES, EN_A
from .runner import verify_bindings, verify_budget, verify_locations


def source(file, line, column=5):
    return dict(file=file, line=line, column=column)


def binding(path, definition, *sources):
    return dict(instance=path, definition=definition, port="clk", root_port="clk",
                sources=list(sources))


class TestVerifier(unittest.TestCase):
    def test_shared_specialization_keeps_path_identity(self):
        case, = (c for c in CASES if c.name == "shared")
        bindings = [
            binding("Pair.narrow", "Lane$W$8"),
            binding("Pair.wide", "Lane$W$8", source("wide.xumt", 2)),
            binding("Pair.narrow.counter", "Counter$W$8"),
            binding("Pair.wide.counter", "Counter$W$8"),
        ]
        verify_bindings(case, bindings)
        with self.assertRaises(ValueError):
            verify_bindings(case, bindings[1:])
        with self.assertRaises(ValueError):
            verify_bindings(case, bindings + bindings[2:])
        bindings[0]["sources"], bindings[1]["sources"] = bindings[1]["sources"], []
        with self.assertRaises(ValueError):
            verify_bindings(case, bindings)

    def test_clock_binding_tracks_call_site_and_declaration(self):
        wide = binding("Pair.wide", "Lane$W$16")
        wide.update(file="Lane.xum", declared_at=dict(line=2, column=8, end_column=11),
                    call=dict(file="Pair.xum", line=8, column=14, end_column=18))
        verify_locations(CASES[0], [wide])
        wide["call"]["line"] = 7
        with self.assertRaises(ValueError):
            verify_locations(CASES[0], [wide])

    def test_output_budget_must_retain_terms(self):
        budget = dict(port="a", direction="output", width=8, clock="clk", edge="rising",
                      min_ns="-3/10", max_ns="8/5", sources=[source("Pair.xumt", 4)])
        with self.assertRaises(KeyError):
            verify_budget(budget, A)
        budget["terms"] = dict(trace_min_ns="1/5", trace_max_ns="3/5", setup_ns="1",
                               hold_ns="1/2", skew_min_ns="0", skew_max_ns="0")
        verify_budget(budget, A)
        budget["terms"]["hold_ns"] = "-1/2"
        with self.assertRaises(ValueError):
            verify_budget(budget, A)

    def test_direct_input_decimal_rounding_and_wrong_type_rejected(self):
        budget = dict(port="en_a", direction="input", width=1, clock="clk", edge="rising",
                      min_ns="1/5", max_ns="11/10", sources=[source("Pair.xumt", 3)])
        verify_budget(budget, EN_A)
        for change in (dict(min_ns=0.2), dict(min_ns="0.2"), dict(width=True), dict(terms={}),
                       dict(sources=[source("Pair.xumt", 2)])):
            with self.assertRaises(ValueError):
                verify_budget(budget | change, EN_A)
