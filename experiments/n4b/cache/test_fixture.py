from struct import unpack_from
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from ...n4a import layout
from ...r7 import GRAPH
from .. import firmware
from . import FAULTS, MODES, initial, prepare, program


def target(code, pc):
    op, = unpack_from("<I", code, pc)
    if op & 0xfff != 0x6f:
        raise ValueError("not jal zero")
    displacement = ((op >> 21 & 1023) << 1 | (op >> 20 & 1) << 11 | (op >> 12 & 255) << 12)
    return pc + displacement - ((op >> 31) << 20)


class TestExtension(unittest.TestCase):
    def test_two_input_words(self):
        reference = layout.initial()
        changed = [i for i, (a, b) in enumerate(zip(initial(), reference, strict=True)) if a ^ b == 255]
        self.assertEqual(changed, [*range(64, 68), *range(2112, 2116)])
        self.assertTrue(all(a == b or a ^ b == 255 for a, b in zip(initial(), reference)))

    def test_loop_patch(self):
        for profile in firmware.PROFILES:
            code = program(profile)
            site = 0x48 if profile.startswith("irq") else 0x2c
            self.assertEqual(target(code, site), 0x300)
            self.assertEqual(target(code, 0x314), site+4)
            restored = bytearray(code)
            restored[site:site+4] = code[0x300:0x304]
            restored[0x300:0x318] = bytes(24)
            self.assertEqual(restored, firmware.image(profile))

    def test_same_firmware_every_mode(self):
        for mode in MODES + FAULTS:
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                design, graph, _ = prepare(work, mode, "poll")
                self.assertEqual(graph[design.name]["cache"], "WordCache")
                self.assertEqual(graph["WordCache"], GRAPH["WordCache"])
                self.assertEqual(graph[design.name]["dma"], "ConvDma")
                self.assertIn("lower_rsp_data", design.outputs)
                self.assertIn("local_rsp_data", design.outputs)
                self.assertIn("cache_dma = "+str(int(mode != "buffers")),
                              (work/f"{design.name}.xdl").read_text())
