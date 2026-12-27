"""Ensure annotations and storage cannot silently change total hardware cost."""

from copy import deepcopy
import unittest

from .paths import longest, return_flops
from .report import check_response, check_return_delta, costs, review


class Costs(unittest.TestCase):
    def setUp(self):
        kinds = {"$_DFF_P_": 2, "$_OR_": 3, "$scopeinfo": 4}
        path = dict(start="en", end="r.E", gates={"$_OR_": 2})
        self.record = dict(mapped=dict(flops=2, cells=5),
                           logic=dict(kinds=kinds, metadata=4, combinational=3, depth=2, path=path))

    def test_scope_is_not_hardware(self):
        costs(self.record)
        for group, field, value in (("mapped", "cells", 9), ("mapped", "flops", 1),
                                    ("logic", "depth", 4), ("logic", "metadata", 3)):
            record = deepcopy(self.record)
            record[group][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                costs(record)

    def test_latch(self):
        kinds = self.record["logic"]["kinds"]
        kinds["$_DLATCH_P_"] = kinds.pop("$_OR_")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            costs(self.record)

    def test_incomplete(self):
        with self.assertRaisesRegex(ValueError, "three configurations"):
            review(dict(projects={"axi/poll": {}}))

    def test_crossing_flop_is_forbidden(self):
        top = dict(ports=dict(a=dict(direction="input", bits=[1]),
                              q=dict(direction="output", bits=[5])),
                   netnames=dict(r=dict(bits=[3])),
                   cells=dict(a=dict(type="$_NOT_", connections=dict(A=[1], Y=[2])),
                              r=dict(type="$_DFFE_PP_", connections=dict(C=[9], E=[2], D=[1], Q=[3])),
                              b=dict(type="$_OR_", connections=dict(A=[3], B=[1], Y=[4])),
                              c=dict(type="$_NOT_", connections=dict(A=[4], Y=[5]))))
        self.assertEqual(longest(top), dict(start="r.Q", end="q", gates={"$_OR_": 1, "$_NOT_": 1}))
        top["ports"]["q"]["bits"] = [3]
        top["cells"]["r"]["connections"]["E"] = [5]
        self.assertEqual(longest(top)["end"], "r.E")

    def test_depth_witness(self):
        path = self.record["logic"]["path"]
        path["gates"] = {"$_OR_": 1}
        with self.assertRaisesRegex(ValueError, "depth mismatch"):
            costs(self.record)
        path["gates"] = {"$_DFF_P_": 2}
        with self.assertRaisesRegex(ValueError, "on path"):
            costs(self.record)

    def test_unneeded_word_survives_without_valid_flag(self):
        # Prior bypass lowering folded buffered but left all data flops.
        cells = {i: dict(type="$_DFFE_PP_", connections=dict(Q=[i])) for i in range(1, 34)}
        nets = {"board.soc.fabric.buffered": dict(bits=["0"]),
                "board.soc.fabric.value": dict(bits=list(range(1, 33)))}
        top = dict(cells=cells, netnames=nets)
        self.assertEqual(return_flops(top), dict(buffered=0, value=32))
        with self.assertRaisesRegex(ValueError, "fast:.*response flops"):
            check_response("fast", return_flops(top))
        nets["board.soc.fabric.buffered"]["bits"] = [33]
        check_response("ahb", return_flops(top))
        nets.clear()
        check_response("fast", return_flops(top))
        with self.assertRaisesRegex(ValueError, "ahb:.*response flops"):
            check_response("ahb", return_flops(top))

    def test_hidden_return_register(self):
        # A removed name alone does not show that data registers disappeared.
        reg, direct = dict(flops=10348), dict(flops=10347)
        projects = {"ahb/poll": {"v": dict(mapped=reg)}, "fast/poll": {"v": dict(mapped=direct)}}
        with self.assertRaisesRegex(ValueError, "33 fewer"):
            check_return_delta(projects)
        direct["flops"] -= 32
        check_return_delta(projects)
