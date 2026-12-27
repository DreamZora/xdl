"""Independent guard against wire loss, inversion and malformed gate graphs."""
from copy import deepcopy
import unittest

from .wide import packed
from ..stage13.cases import Case


def one():
    case = Case("One", {}, dict(a=1, b=1), dict(q=2),
                [(dict(a=a, b=b), dict(q=a*b)) for a in range(2) for b in range(2)])
    return case, dict(ports=dict(a=dict(direction="input", bits=[2]), b=dict(direction="input", bits=[3]),
                                 q=dict(direction="output", bits=[4, "0"])),
                      cells=dict(z=dict(type="$_AND_", connections=dict(A=[2], B=[3], Y=[4]))))


class Packed(unittest.TestCase):
    def test_closed_gate_graph(self):
        case, module = one()
        packed(module, case)
        for fault in ("polarity", "msb", "cycle", "unconnected", "duplicate"):
            bad = deepcopy(module)
            cell = bad["cells"]["z"]
            if fault == "polarity":
                cell["type"] = "$_OR_"
            if fault == "msb":
                bad["ports"]["q"]["bits"].reverse()
            if fault == "cycle":
                cell["connections"]["B"] = [4]
            if fault == "unconnected":
                cell["connections"]["B"] = [5]
            if fault == "duplicate":
                bad["cells"]["extra"] = cell
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                packed(bad, case)
