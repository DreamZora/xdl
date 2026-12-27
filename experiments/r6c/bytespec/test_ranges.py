"""Boundary examples fixed independently of the split loop."""
import unittest

from . import BASE, SIZE, copy, plan, valid


class Ranges(unittest.TestCase):
    def test_order_and_adjacency(self):
        for n in (1, 3, 4, 5, 15, 16, 17, 4095, 4096):
            first, last = BASE, BASE + ((n+3)//4)*4
            self.assertTrue(valid(first, last, n))
            self.assertTrue(valid(last, first, n))
            self.assertFalse(valid(first, last-4, n))
            self.assertFalse(valid(last-4, first, n))

    def test_bad_commands(self):
        for src, dst, count in (
            (BASE-4, BASE, 4), (BASE, BASE+SIZE, 1), (BASE+SIZE-4, BASE, 5),
            (0xfffffffc, BASE, 8), (BASE, (1 << 32)+BASE+4, 1),
            (BASE+1, BASE+4, 1), (BASE, BASE+2, 1), (BASE, BASE, 1),
            (BASE, BASE+4096, 4097), (BASE, BASE+4, 0), (BASE, BASE+4, -1),
            (BASE, BASE+4, True), (float(BASE), BASE+4, 1), (BASE, None, 1),
        ):
            with self.subTest(src=src, dst=dst, count=count):
                self.assertIs(valid(src, dst, count), False)
                with self.assertRaisesRegex(ValueError, "invalid DMA range"):
                    plan(src, dst, count)
                with self.assertRaisesRegex(ValueError, "invalid DMA range"):
                    copy(bytes(SIZE), src, dst, count)

    def test_both_boundaries_may_split_the_same_command(self):
        src, dst = BASE+0xffc, BASE+0x2ff8
        expected = [(src, dst, 4), (src+4, dst+4, 4), (src+8, dst+8, 16),
                    (src+24, dst+24, 3)]
        self.assertEqual(plan(src, dst, 27), expected)
        self.assertEqual(plan(dst, src, 27), [(b, a, n) for a, b, n in expected])
        self.assertEqual(plan(BASE+4, BASE+0x2000, 16), [(BASE+4, BASE+0x2000, 16)])
        self.assertEqual(plan(BASE, BASE+SIZE-4, 4), [(BASE, BASE+SIZE-4, 4)])

    def test_byte_copy_preserves_high_lanes_and_reverse_source(self):
        data = bytes(range(256)) * (SIZE//256)
        for length in range(1, 5):
            got = copy(data, BASE+SIZE-4, BASE, length)
            self.assertEqual(got, bytes(range(252, 252+length)) + data[length:])
        for malformed in (data[:-1], data+b"a"):
            with self.assertRaisesRegex(ValueError, "byte image"):
                copy(malformed, BASE, BASE+4, 1)
