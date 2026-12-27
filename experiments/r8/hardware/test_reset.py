"""Reset incident, fixed simulation and physical pin round trip."""

import json
from pathlib import Path
import unittest

from .guards import disabled

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE/name).read_bytes())


class Reset(unittest.TestCase):
    def test_mask_must_depend_on_direct_assertion(self):
        conjunction = dict(A=[2], B=[3], Y=[4])
        module = dict(ports={"rst_n": dict(bits=[2])}, cells={
            "mask": dict(type="$logic_and", connections=conjunction),
            "store": dict(type="$mem_v2", connections=dict(WR_EN=[4])),
        })
        self.assertEqual(disabled(module, False, 1), 1)
        for bit in ("0", "1", 5):
            conjunction["A"] = [bit]
            with self.assertRaisesRegex(ValueError, "write enable 0"):
                disabled(module, False, 1)

    def test_guarded_pin_coverage(self):
        final, guards = read("final-map.json"), read("guards.json")
        self.assertEqual(len(final["resets"]["pins"]), 17)
        self.assertEqual(final["resets"]["domains"]["SharedRam.core"], "xdl$core$reset")
        self.assertEqual(final["resets"]["writes"], {
            m: dict(signal="rst_n", active_high=False) for m in ("R8Top.bytes$slots", "SharedRam.cells")
        })
        self.assertTrue(final["compared_bytes"])
        self.assertEqual(guards["compiler"], final["compiler"])
        for target in ("sv", "v", "rtlil", "gates"):
            expected = (32, 8192) if target == "gates" else (8, 32)
            result = guards["targets"][target]
            self.assertEqual((result["fifo"], result["ram"]), expected)
            self.assertEqual(result["sha256"], final["exports"][target]["sha256"])

    def test_replayed_same_inputs_and_different_hardware(self):
        before, after = read("before-reset/results.json"), read("results.json")
        final = read("final-map.json")
        self.assertEqual(after["tools"]["compiler_sha256"], final["replay_compiler"])
        self.assertEqual(after["project"]["netmap"], final["replay_netmap"])
        self.assertNotEqual(after["project"]["netmap"], final["netmap"])
        for key in ("graph", "sources", "images", "instances"):
            self.assertEqual(before["project"][key], after["project"][key])
        for key in ("bench_sha256", "observed"):
            self.assertEqual(before[key], after[key])
        for key in ("reference", "gpio_low", "lost_frame"):
            self.assertEqual(read("before-reset/faults.json")[key], read("faults.json")[key])
        for target in ("sv", "v", "rtlil", "gates"):
            original = before["project"]["exports"][target]
            current = after["project"]["exports"][target]
            self.assertNotEqual(original["sha256"], current["sha256"])
            self.assertEqual(final["exports"][target], {k: current[k] for k in ("bytes", "sha256")})
            old, new = before["targets"][target], after["targets"][target]
            self.assertEqual(old["clocks"], new["clocks"])
            self.assertEqual(old["combinational"]+2, new["combinational"])
            for phase in ("raw", "mapped"):
                self.assertEqual(old[phase]["sha256"], new[phase]["sha256"])
