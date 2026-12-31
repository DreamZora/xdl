"""Scripted software-visible effects, independent of device and Xumi timing."""
from struct import unpack_from
import unittest

from ...mcu.firmware import verify
from ...n4a import layout
from . import CONTROL, EXIT, PROFILES, RAM, STOP, TEXT, UART, WORK, image
from .audit import _program


def _script(profile):
    """Split a work pair by IRQ service, or poll busy once before completion."""
    irq = profile.startswith("irq")
    retry = profile.endswith("_retry")
    before, after = layout.initial(), layout.expected()
    for job, offset in ((1, 0), (2, 2048)):
        base = RAM+offset
        saved, = unpack_from("<I", before, offset+WORK)
        value = saved
        yield "W", CONTROL+4, base
        yield "R", CONTROL+4, base
        yield "R", base+WORK, saved
        for result in ([4, 2] if retry and job == 1 else [2]):
            yield "W", CONTROL, 1
            for iteration in range(2):
                yield "R", base+WORK, value
                value += 1
                if iteration and irq:
                    yield "IRQ", result
                    yield "R", CONTROL, result
                    yield "W", CONTROL, 2
                    yield "R", CONTROL, 0
                    yield ("MRET",)
                yield "W", base+WORK, value
                yield "R", UART+8, 1
                if not irq:
                    yield "R", CONTROL, result if iteration else 1
            if not irq:
                yield "W", CONTROL, 2
                yield "R", CONTROL, 0
        yield "W", base+WORK, saved
        for relative in (512, 696+512, 1280, 172+1280):
            yield "R", base+relative, unpack_from("<I", after, offset+relative)[0]
        yield "R", UART+8, 1
        yield "W", UART, 48+job
    yield "R", UART+8, 1
    yield "W", RAM, 1


class TestControl(unittest.TestCase):
    def test_all_roms_are_complete(self):
        self.assertEqual(len({image(p) for p in PROFILES}), 4)
        for p in PROFILES:
            rom = image(p)
            self.assertEqual(len(rom), 1024)
            self.assertEqual(unpack_from("<I", rom, STOP-0x80000000)[0], 0x6f)
            self.assertEqual(rom[TEXT:], bytes(1024-TEXT))
            with self.assertRaisesRegex(ValueError, "length"):
                verify(rom[:TEXT-4], rom[:TEXT])

    def test_every_event_required(self):
        for p in PROFILES:
            events = list(_script(p))
            report = _program(events, p)
            self.assertEqual(report["starts"], 2 + int(p.endswith("_retry")))
            self.assertEqual(report["scratch"], report["starts"] * 2)
            self.assertEqual(report["polls"], 0 if p.startswith("irq") else report["scratch"])
            for i in range(len(events)):
                with self.subTest(profile=p, index=i), self.assertRaises(ValueError):
                    _program(events[:i] + events[i+1:], p)

    def test_wrong_result_or_retry(self):
        events = list(_script("irq_retry"))
        for i, event in enumerate(events):
            if event[0] in ("W", "R"):
                bad = [*events]
                bad[i] = (*event[:2], event[2] ^ 1)
                with self.subTest(event=i), self.assertRaises(ValueError):
                    _program(bad, "irq_retry")
        for p in ("poll", "irq", "poll_retry"):
            with self.assertRaises(ValueError):
                _program(events, p)
        with self.assertRaises(ValueError):
            _program(events + [("W", EXIT, 1)], "irq_retry")
