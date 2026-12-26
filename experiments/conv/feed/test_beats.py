from types import SimpleNamespace
import unittest

from . import beats


class Memory:
    def __init__(self, size):
        self.size = size
        self.reads = []

    def __len__(self):
        return self.size

    def __getitem__(self, index):
        if not 0 <= index < self.size:
            raise IndexError(index)
        self.reads.append(index)
        return index - 128


class ExternalReads(unittest.TestCase):
    def test_every_read_including_tail(self):
        case = SimpleNamespace(pixels=Memory(189), weights=Memory(135))
        stream = beats(case)
        self.assertEqual(len(stream), 486)
        self.assertEqual([(b.mb, b.nb, b.k) for b in stream],
                         [(i // 54, i // 27 % 2, i % 27) for i in range(486)])
        for memory, rows, count in (
            (case.pixels, [b.a_addr for b in stream], 1890),
            (case.weights, [b.b_addr for b in stream], 1215),
        ):
            self.assertEqual(len(memory.reads), count)
            self.assertEqual(memory.reads, [a for row in rows for a in row if a is not None])
            self.assertEqual(set(memory.reads), set(range(memory.size)))
        first, cross, last = stream[0], stream[54], stream[-1]
        self.assertEqual(first.a_addr, (0, 3, 6, 9))
        self.assertEqual(first.a, 0x89868380)
        self.assertEqual(first.b_addr, (0, 27, 54, 81))
        self.assertEqual(first.b, 0xd1b69b80)
        # m=6 ends the first output row. m=7 starts one full input row lower.
        self.assertEqual(cross.a_addr, (12, 15, 18, 27))
        self.assertEqual(last.a_addr, (182, 185, 188, None))
        self.assertEqual(last.b_addr, (134, None, None, None))
        self.assertEqual(last.a, 0xa53c3936)
        self.assertEqual(last.b, 0x5a5a5a06)

    def test_invalid_extent_rejected_before_reads(self):
        for a, b in [(188, 135), (190, 135), (189, 134), (189, 136)]:
            case = SimpleNamespace(pixels=Memory(a), weights=Memory(b))
            with self.assertRaisesRegex(ValueError, "NHWC"):
                beats(case)
            self.assertFalse(case.pixels.reads or case.weights.reads)
