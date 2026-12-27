"""Check the archived boot, observable pins, memory and configuration boundaries offline."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import firmware, generate, system

HERE = Path(__file__).resolve().parent
REPORT = json.loads((HERE / "results.json").read_bytes())


def serial(starts):
    result = [1] * 24001
    for start, word in zip(starts, b"R8\n", strict=True):
        frame = [0] + [(word >> n) & 1 for n in range(8)] + [1]
        for i, bit in enumerate(frame):
            pos = start + i * 100
            result[pos:pos+100] = [bit] * 100
    return result


class IntegrationTests(unittest.TestCase):
    def test_generated_debug_sources_images_and_independent_hardware_are_current(self):
        for mode in generate.MODES:
            with self.subTest(mode=mode), TemporaryDirectory() as folder:
                work = Path(folder)
                command = generate.materialize(work, mode, debug=True)
                raw = (work/"project.json").read_bytes()
                self.assertEqual(sha256(raw).hexdigest(), REPORT["cases"][mode]["manifest"])
                manifest = json.loads(raw)
                self.assertEqual(manifest["args"], command)
                self.assertEqual("WordCache" in manifest["libraries"], mode == "handoff")
                self.assertEqual(manifest["clocks_hz"], dict(sys_clk=25000000, io_clk=12500000))
                self.assertIn("warm_reset ? 0 :", (work/"DmaSoc.xdl").read_text())
                self.assertIn("store & !warm_reset", (work/"SharedRam.xdl").read_text())
                self.assertNotIn("warm_reset", (work/"UartTx.xdl").read_text())
        hardware = json.loads((HERE/"hardware/results.json").read_bytes())
        self.assertEqual(REPORT["cases"]["handoff"]["pins"], hardware["observed"])

    def test_routed_configuration_matches_the_pin_replay_and_boot_images(self):
        routed = json.loads((HERE/"board/mcu.json").read_bytes())
        replay = json.loads((HERE/"hardware/results.json").read_bytes())["project"]
        final = json.loads((HERE/"hardware/final-map.json").read_bytes())
        self.assertFalse(routed["before_reset_fix"])
        self.assertEqual(routed["sv_sha256"], replay["exports"]["sv"]["sha256"])
        self.assertEqual(routed["sv_sha256"], final["exports"]["sv"]["sha256"])
        self.assertEqual(routed["instances"], replay["instances"] + 1)
        self.assertEqual(routed["definitions"], len(replay["graph"]))
        with TemporaryDirectory() as folder:
            work = Path(folder)
            generate.materialize(work, mode="handoff", debug=True)
            debug = json.loads((work/"project.json").read_bytes())
        for key, image in debug["images"].items():
            self.assertEqual(image["sha256"], routed["images"][key])
            self.assertEqual(image["sha256"], replay["images"][image["path"]])
        for key, hz in debug["clocks_hz"].items():
            self.assertEqual(hz, routed["clocks"][key]["clock_hz"])
        tx = REPORT["cases"]["handoff"]["uart"]["bytes_hex"]
        for model in ("firmware", "mapped"):
            self.assertEqual(tx, routed["simulation"][model].split()[1])

    def test_device_stop_is_distinct_from_system_completion(self):
        for label, case in REPORT["cases"].items():
            with self.subTest(label=label):
                shifted = label == "paused"
                line = serial(case["uart"]["starts"])
                self.assertEqual(system.serial_check(line, shifted), case["uart"])
                self.assertEqual(case["uart"]["bytes_hex"], "52380a")
                self.assertEqual(case["uart"]["io_edges"], 5400 if shifted else 6000)
                if shifted:
                    self.assertTrue(all(8400 <= 2*i < 10800 for i in case["firmware"]["push_at"]))
                else:
                    self.assertLess(case["pins"]["done"], case["uart"]["starts"][1])
        self.assertEqual(REPORT["cases"]["paused"]["firmware"], REPORT["cases"]["handoff"]["firmware"])

    def test_bad_serial_timing_and_dropped_second_word_are_detected(self):
        starts = REPORT["cases"]["handoff"]["uart"]["starts"]
        line = serial(starts)
        line[starts[1]] = 1
        with self.assertRaisesRegex(ValueError, "off edge"):
            system.serial_check(line, False)
        line[starts[1]:starts[2]] = [1] * 1000
        with self.assertRaisesRegex(ValueError, "serial stream"):
            system.serial_check(line, False)
        line = serial(starts)
        line[starts[0]+4:starts[0]+8] = [1] * 4
        with self.assertRaisesRegex(ValueError, "symbol"):
            system.serial_check(line, False)

    def test_dma_span_and_the_last_three_protected_bytes(self):
        expected = firmware.expected()
        rom = firmware.image()
        writes = []
        for offset in (64, *range(512, 768, 4), 1008, 1012, 1020):
            writes.append(dict(wd_reset=0, wr_fire=1, wr_strb=1 if offset == 764 else 15,
                               wr_data=int.from_bytes(expected[offset:offset+4], "little"),
                               grant_addr=0x80004000+offset, grant_dma=int(512 <= offset < 768)))
        self.assertEqual(system.memory_check(writes, expected, rom), REPORT["cases"]["off"]["memory"])
        # A grant before a watchdog edge is visible even when the RAM write
        # is cancelled. The following write to this address must count once.
        cancelled = dict(writes[11], wd_reset=1, wr_data=0xca8a4a0a)
        collision = writes[:11] + [cancelled] + writes[11:]
        self.assertEqual(system.memory_check(collision, expected, rom), REPORT["cases"]["off"]["memory"])
        cancelled["wd_reset"] = 0
        with self.assertRaisesRegex(ValueError, "257 enabled bytes"):
            system.memory_check(collision, expected, rom)
        damaged = bytearray(expected)
        damaged[765] ^= 1
        with self.assertRaisesRegex(ValueError, "RAM scan"):
            system.memory_check(writes, damaged, rom)
        writes[64]["wr_strb"] = 15
        with self.assertRaisesRegex(ValueError, "256 enabled bytes"):
            system.memory_check(writes, expected, rom)

    def test_switch_rollback_and_image_replacement(self):
        edits = REPORT["edits"]
        valid = [e for e in edits if "hit" in e]
        self.assertEqual([e["checked"] for e in valid], [24257]*6)
        self.assertEqual([len(e["rebuilt"]) for e in valid], [20, 0, 2, 4, 0, 3])
        self.assertEqual([e["hit"] for e in valid], [False, True, False, False, True, False])
        self.assertEqual(edits[4]["rejected"], "E_CDC")
        self.assertEqual(edits[6]["rejected"], "E_MISMATCH")
        self.assertEqual(edits[6]["event"]["index"], 32)
        self.assertEqual(edits[6]["event"]["signal"], "insn")
        self.assertEqual(set(edits[7]["rebuilt"]), {"BootRom", "DmaSoc", "R8Top"})
        seen = {e["ir_timing_sha256"] for e in valid if e["mode"] == "handoff"}
        self.assertEqual(len(seen), 1)
        self.assertNotIn(edits[2]["ir_timing_sha256"], seen)

    def test_control_deadline_and_execution_boundary(self):
        c = REPORT["control"]
        self.assertEqual((c["write_errors"], c["read_errors"]), (7, 1))
        self.assertEqual((c["refresh"]-c["arm"], c["timeout"]-c["refresh"]), (64, 64))
        self.assertIn("E_TARGET", REPORT["engines"]["orc"])
        self.assertIn("E_TARGET", REPORT["engines"]["interpreter"])
        for name, case in REPORT["cases"].items():
            f = case["firmware"]
            self.assertEqual(f["watchdog_reset"] - f["watchdog_arm"], 65)
            self.assertEqual(f["source_stores"], 1 if name == "off" else 4)
            self.assertEqual(f["dma_words"], 64)
            self.assertLess(f["irq_enter"], f["mret"])
            self.assertLess(f["mret"], f["signature_retire"])
            self.assertLess(f["signature_retire"], f["result_retire"])
            self.assertEqual(case["memory"]["dma_bytes"], 253)
