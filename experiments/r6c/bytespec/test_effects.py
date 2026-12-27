"""Distinguish enabled-byte history from byte equality at the end."""
import unittest

from . import BASE, SIZE, copy
from .cases import COMMAND, DST, IMAGE, LENGTH, SRC, first_errors, prefix, words
from .effects import Stop, check, recover


class Effects(unittest.TestCase):
    def test_little_endian_and_unselected_lanes(self):
        src, dst = BASE, BASE+SIZE-4
        image = bytes.fromhex("11223344") + bytes(SIZE-8) + bytes.fromhex("aabbccdd")
        for length, want in enumerate(("11bbccdd", "1122ccdd", "112233dd", "11223344"), 1):
            records = [(dst, 0x44332211, (1 << length)-1)]
            actual = image[:-4] + bytes.fromhex(want)
            check(image, src, dst, length, records, actual)
            self.assertEqual(copy(image, src, dst, length), actual)

    def test_write_error_checks_empty_sparse_and_full_physical_logs(self):
        records = words(*COMMAND)
        stop = Stop("write_error", 2, 4)
        check(IMAGE, *COMMAND, records[:2], prefix(8), stop=stop)
        check(IMAGE, *COMMAND, records[:6], prefix(24), stop=stop)
        expected = bytearray(prefix(8))
        for i in (8, 10, 23):
            expected[DST-BASE+i] = IMAGE[SRC-BASE+i]
        applied = records[:2] + [(*records[2][:2], 5), (*records[5][:2], 8)]
        check(IMAGE, *COMMAND, applied, bytes(expected), stop=stop)

    def test_equal_bytes_do_not_hide_repeated_or_omitted_events(self):
        blank = bytes(SIZE)
        records = words(*COMMAND, blank)
        for faulty in (records[:-1], records[:2] + records[1:], records[1:], records + records[:1]):
            with self.assertRaisesRegex(ValueError, "repeated|missing"):
                check(blank, *COMMAND, faulty, blank)
        with self.assertRaisesRegex(ValueError, "missing"):
            check(blank, *COMMAND, [], blank, stop=Stop("reset", 2, 0))

    def test_masked_write_not_permitted_after_failed_read(self):
        records = words(*COMMAND)
        check(IMAGE, *COMMAND, records[:2], prefix(8), stop=Stop("read_error", 2, 4))
        with self.assertRaisesRegex(ValueError, "outside permitted"):
            recover(IMAGE, *COMMAND, records[:2] + [(*records[2][:2], 1)],
                    stop=Stop("read_error", 2, 4))

    def test_reset_and_failed_final_response_can_retain_every_byte(self):
        for reason in ("reset", "write_error"):
            stop = Stop(reason, 3, 1)
            check(IMAGE, *COMMAND, words(*COMMAND), prefix(LENGTH), stop=stop)
        check(IMAGE, *COMMAND, [], IMAGE, stop=Stop("reset", 0, 0))

    def test_malformed_stop_and_unaccepted_write(self):
        for stop in (Stop("reset", 4, 0), Stop("reset", -1, 1), Stop("reset", 3, 2),
                     Stop("write_error", 2, 3), Stop("other", 1, 1), Stop("read_error", 2, 5)):
            with self.subTest(stop=stop), self.assertRaises(ValueError):
                recover(IMAGE, *COMMAND, [], stop=stop)

    def test_first_difference_locations(self):
        expected = {
            "cross_src": "burst 0:", "cross_dst": "burst 1:", "short": "burst 2:",
            "duplicate": "write 2 at 0x80006ff8: repeated",
            "missing_lane": "write 7 at 0x80007010: invalid applied mask 3 ",
            "tail_overwrite": "write 7 at 0x80007010: invalid applied mask 15 ",
            "wrong_data": "write 4 at 0x80007004 lane 2:", "lost_last": "missing write at 0x80007010",
            "source_damage": "guard byte 0x80004ffc:", "left_guard": "guard byte 0x80006ff7:",
            "right_guard": "guard byte 0x80007013:", "omitted_byte": "destination byte 0x80007012:",
            "undrained": "burst 2: read_error after 3/4",
            "failed_read_written": "write 3 at 0x80007000: outside",
            "write_after_error": "write 7 at 0x80007010: outside",
            "reset_before_acceptance": "write 4 at 0x80007004: outside",
            "rolled_back": "destination byte 0x80007000:",
        }
        observed = first_errors()
        self.assertEqual(observed.keys(), expected.keys())
        for name, message in observed.items():
            with self.subTest(name=name):
                self.assertTrue(message.startswith(expected[name]), message)
