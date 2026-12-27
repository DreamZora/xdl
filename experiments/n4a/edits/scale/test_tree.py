import unittest

from . import SIZES, circuit, estimate, layout, stimulus


class Tree(unittest.TestCase):
    def test_cardinality(self):
        for size in (*SIZES, 65536, 65537, 102292, 102293):
            for mixed in (False, True):
                inputs = layout(size, mixed)
                cost = estimate(inputs)
                self.assertEqual(cost["children"], size)
                self.assertEqual(sum(cost["copies"].values()), size+1)
                self.assertEqual(len(cost["copies"]), cost["specializations"])
                self.assertEqual(cost["records"] > 1 << 20, size > 102292)
                if mixed:
                    self.assertEqual(len({w for _, w in inputs}), 16)
                else:
                    self.assertEqual(cost["register_bits"], cost["leaves"]*8)

    def test_first_exchange(self):
        for mixed, index in ((False, 2), (True, 6)):
            shape = layout(100000, mixed)
            rows, _ = stimulus(shape)
            self.assertEqual(set(circuit(shape)), set(circuit(shape, True)))
            peer = "x16" if mixed else "x1"
            first = next(i for i, (p, _, _) in enumerate(rows, 1) if p["x0"] != p[peer])
            self.assertEqual(first, index)
