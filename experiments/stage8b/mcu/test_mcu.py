"""Exercise actual archived traces and mutations that a final signature can miss."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import Event, RAM, ROM, SIZE, _apply, golden, replay, summary


def mutate(case, target, **changes):
    return replace(case, events=tuple(e._replace(**changes) if e is target else e
                                      for e in case.events))


class MemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full = golden("r4c", "full")
        cls.moved = golden("r4c", "moved")
        cls.irq = golden("r6a2", "irq")
        cls.poll = golden("r6a2", "poll")

    def test_firmware_swap_and_restore(self):
        for a, b, location in ((self.full, self.moved, "0x80000001"),
                               (self.irq, self.poll, "0x800000fc")):
            with self.subTest(profile=b.profile):
                self.assertEqual(replay(a), replay(b))
                with self.assertRaisesRegex(ValueError, location):
                    replay(b, rom=a.rom)
                self.assertEqual(replay(a, rom=a.rom), a.final)
        with self.assertRaisesRegex(ValueError, "initial RAM"):
            replay(self.irq, ram=self.full.final)

    def test_all_bytes_even_the_unfetched_tail(self):
        case = self.full
        with self.assertRaisesRegex(ValueError, "expected 1024 bytes, got 1023"):
            replay(case, rom=case.rom[:-1])
        with self.assertRaisesRegex(ValueError, "0x800003ff"):
            replay(case, rom=case.rom[:-1]+b"\1")
        with self.assertRaisesRegex(ValueError, "0x800007ff"):
            replay(case, final=case.final[:-1]+b"\1")
        with self.assertRaisesRegex(ValueError, "0x80000401"):
            replay(case, final=b"\1\1"+case.final[2:])

    def test_first_read_error_and_missing_zero_strobe(self):
        store = next(e for e in self.full.events if e.port == "s1")
        with self.assertRaisesRegex(ValueError, "sample 78 .*0x80000404"):
            replay(mutate(self.full, store, mask=1))
        with self.assertRaisesRegex(ValueError, "sample 63 RAM"):
            replay(mutate(self.full, store, mask=7))
        zero = next(e for e in self.irq.events if e.port == "s1" and e.data == 0)
        with self.assertRaisesRegex(ValueError, "RAM transfer count"):
            replay(replace(self.irq, events=tuple(e for e in self.irq.events if e != zero)))

    def test_bad_routes_and_unwritten_guard(self):
        fetch = next(e for e in self.full.events if e.port == "s0")
        for address in (ROM-4, ROM+2, RAM):
            with self.assertRaisesRegex(ValueError, "outside window"):
                replay(mutate(self.full, fetch, address=address))
        with self.assertRaisesRegex(ValueError, "invalid W"):
            replay(mutate(self.full, fetch, op="W"))
        store = next(e for e in self.irq.events if e.port == "s1")
        with self.assertRaisesRegex(ValueError, "guard write"):
            replay(mutate(self.irq, store, address=RAM+48, data=0))
        probe = next(e for e in self.moved.events if e.port == "m1")
        with self.assertRaisesRegex(ValueError, "error probes"):
            replay(mutate(self.moved, probe, address=ROM))

    def test_separate_last_word_and_byte_lane_probe(self):
        # Firmware writes are all full words. Exercise noncontiguous masks
        # at the upper boundary separately, outside the firmware workload.
        block = bytearray([0x5a]*SIZE)
        probe = Event(1, "s1", "W", RAM+SIZE-4, 0b1001, 0x11223344, 0)
        _apply(probe, bytes(SIZE), block, SIZE)
        self.assertEqual(block, b"\x5a"*(SIZE-4) + b"\x44\x5a\x5a\x11")
        with self.assertRaisesRegex(ValueError, "outside window"):
            _apply(probe._replace(address=RAM+SIZE), bytes(SIZE), block, SIZE)
        with self.assertRaisesRegex(ValueError, "invalid byte mask"):
            _apply(probe._replace(mask=16), bytes(SIZE), block, SIZE)

    def test_reboot_drops_fetch_at_reset(self):
        case = golden("r4c", "reboot")
        self.assertEqual(case.resets, (1, 476))
        self.assertEqual(replay(case), self.full.final)
        fetch = next(e for e in case.events if e.port == "s0" and e.sample >= 476)
        self.assertEqual((fetch.sample, fetch.address), (481, ROM))
        self.assertFalse(any(e.sample == 476 for e in case.events))

    def test_export_memory_only(self):
        with TemporaryDirectory() as temp:
            target = Path(temp) / "cases.json"
            report = summary(export=target)
            cases = json.loads(target.read_text())
        self.assertEqual(len(cases), 10)
        self.assertEqual([sum(r[k] for r in report) for k in
                          ("samples", "fetches", "reads", "writes", "errors")],
                         [15159, 1294, 7, 61, 21])
        for case, row in zip(cases, report, strict=True):
            with self.subTest(stage=row["stage"], profile=row["profile"]):
                self.assertEqual((case["stage"], case["profile"]), (row["stage"], row["profile"]))
                self.assertEqual(case["resets"], [1, 476] if row["profile"] == "reboot" else [1])
                self.assertEqual(len(case["events"]), row["fetches"] + row["reads"] + row["writes"])
                self.assertEqual(bytes.fromhex(case["ram"]), bytes(SIZE))
                data = {"rom": bytes.fromhex(case["rom"]), "ram": bytearray(SIZE)}
                self.assertEqual(len(data["rom"]), SIZE)
                previous = 0
                for item in case["events"]:
                    n, offset = item["sample"], item["offset"]
                    self.assertTrue(previous < n < row["samples"] and n not in case["resets"])
                    previous = n
                    self.assertIn(offset, range(0, SIZE, 4))
                    block = data[item["memory"]]
                    word = item["data"].to_bytes(4, "little")
                    if item["write"]:
                        self.assertEqual((item["memory"], item["mask"]), ("ram", 15))
                        block[offset:offset+4] = word
                    else:
                        self.assertEqual(item["mask"], 0)
                        self.assertEqual(block[offset:offset+4], word)
                self.assertEqual(data["ram"].hex(), case["final"])
