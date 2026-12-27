import unittest

from .scale import LANES, SIZES, generate, widths, workload


class TestScale(unittest.TestCase):
    def test_adjacency(self):
        for n in SIZES:
            layout = widths(n)
            self.assertEqual(len(layout) + sum(layout), n)
            self.assertLessEqual(abs(layout[-1] - LANES), 1)
            good, graph = generate(n)
            bad, other = generate(n, exchange=True)
            self.assertEqual(graph, other)
            self.assertEqual([name for name in good if good[name] != bad[name]], ["DmaMatrix.xdl"])

    def test_every_leaf_has_its_own_address_and_selection_history(self):
        # Read each scalar port in temporal order without using the packed oracle.
        for n in (100, 9999, 10000, 10001):
            rows, _ = workload(n)
            identities = set()
            for bank, width in enumerate(widths(n)):
                for lane in range(width):
                    prefer, signature = False, []
                    for pins, post, pre in rows[1:]:
                        bit = 1 << lane
                        cpu = bool(pins[f"c{bank}"] & bit)
                        dma = bool(pins[f"d{bank}"] & bit)
                        ready = bool(pins[f"r{bank}"] & bit)
                        if cpu != dma:
                            signature.append(dma)
                        for observed in (pre, post):
                            accepted = ready and (cpu or dma)
                            owner = accepted and dma and (prefer or not cpu)
                            if (bool(observed[f"grant{bank}"] & bit) != accepted
                                    or bool(observed[f"dma{bank}"] & bit) != owner):
                                self.fail((n, bank, lane, pins))
                            if observed is pre and accepted:
                                prefer = not owner
                    identities.add(tuple(signature))
            self.assertEqual(len(identities), sum(widths(n)))
