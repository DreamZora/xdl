"""Recompute contracts from the pinned snapshots without requiring OpenSTA."""
from copy import deepcopy
import json
import unittest

from ...holdout import original
from ...stage7d.measure import digest
from . import CHECKS, HERE, SCENARIOS, bind, sdc
from .analyze import FAULTS, mutate
from .mapping import LIB_DIGEST, verify_wrapper


class RelationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        # Physical names in the saved SDC and checks remain the ones from that run.
        # Only translate timing filenames passed back to the current L0 binder.
        cls.timing = deepcopy(cls.report["timing"])
        for board in cls.timing.values():
            for clock in board["clocks"]:
                for source in clock["sources"]:
                    source["file"] = source["file"].replace(".xdlt", ".xumt")

    def test_inputs(self):
        migrated = deepcopy(self.report["scenarios"])
        for spec in migrated.values():
            spec["timing"] = spec["timing"].replace(".xdlt", ".xumt")
            for key, path in spec.get("waive", {}).items():
                spec["waive"][key] = path.replace(".xdl$", ".xumi$")
        self.assertEqual(migrated, SCENARIOS)
        self.assertEqual(self.report["liberty_sha256"], LIB_DIGEST)
        for name, value in self.report["inputs"].items():
            folder = HERE.parents[2]/"examples/storage" if name == "event.xdl" else HERE
            file = original(folder) / name
            self.assertEqual(digest(file), value)

    def test_explicit_scope(self):
        for name, changes, reason in (
            ("unknown", dict(target="clk_src"), "SOURCE"),
            ("unknown", dict(waive={}), "SCHEMA"),
            ("generated", dict(output_pin="bridge/clk_dst"), "PINS"),
            ("generated", dict(divide_by=4), "RATIO"),
            ("asynchronous", dict(reason=""), "SCOPE"),
            ("asynchronous", dict(waive={"request": "*"}), "SCOPE"),
        ):
            spec = SCENARIOS[name]
            timing = self.timing[spec["board"]]
            with self.subTest(scenario=name, changes=changes), self.assertRaisesRegex(ValueError, reason):
                bind(name, spec | changes, timing)
        missing = SCENARIOS["generated"].copy()
        del missing["source_pin"]
        with self.assertRaisesRegex(ValueError, "SCHEMA"):
            bind("generated", missing, self.timing["divided"])

    def test_l0_is_required(self):
        spec = SCENARIOS["generated"]
        timing = deepcopy(self.timing["divided"])
        for value, reason in ((self.timing["inputs"], "WAVEFORM|ORIGIN"),
                              (timing | dict(unconstrained_clocks=["clk_dst"]), "SNAPSHOT"),
                              (timing | dict(clocks=timing["clocks"][:1]), "CLOCKS"),
                              (timing | dict(clocks=timing["clocks"]*2), "CLOCKS")):
            with self.subTest(error=reason), self.assertRaisesRegex(ValueError, reason):
                bind("generated", spec, value)
        timing["clocks"][0]["fall_ns"] = "2"
        with self.assertRaisesRegex(ValueError, "WAVEFORM"):
            bind("generated", spec, timing)

    def test_wrong_divider_feedback(self):
        module = dict(ports={"rst_n": dict(bits=[1]), "clk_src": dict(bits=[2])}, cells={
            "bridge": dict(type="EventBridge", connections=dict(rst_n=[1], clk_src=[2], clk_dst=[3])),
            "divider": dict(type="sg13g2_dfrbpq_1", connections=dict(RESET_B=[1], CLK=[2], Q=[3], D=[4])),
            "feedback": dict(type="sg13g2_inv_1", connections=dict(A=[3], Y=[4]))})
        for bit, key in enumerate(("valid_in", "ready_out", "ready_in", "valid_out"), 5):
            module["ports"][key] = dict(bits=[bit])
            module["cells"]["bridge"]["connections"][key] = [bit]
        verify_wrapper(module, "divided")
        module["cells"]["feedback"]["connections"]["A"] = [2]
        with self.assertRaisesRegex(ValueError, "DIVIDER"):
            verify_wrapper(module, "divided")

    def test_actual_coverage(self):
        self.assertEqual(set(self.report["branches"]), {"v", "rtlil"})
        all_checks = {f"{n}.{s}.{kind}" for n, s, kind in CHECKS}
        for result in self.report["branches"].values():
            self.assertEqual(set(result["runs"]), SCENARIOS.keys() | FAULTS.keys())
            self.assertEqual(result["divided_ps"]["FALL"], [25000, 45000, 65000, 85000])
            for name, item in result["runs"].items():
                source = FAULTS[name][0] if name in FAULTS else name
                spec = SCENARIOS[source]
                clocks = bind(source, spec, self.timing[spec["board"]])
                text = sdc(spec, clocks, result["paths"])
                self.assertEqual(item["sdc"], mutate(name, text, result["paths"]))
                if name in FAULTS:
                    self.assertTrue(item["rejected"].startswith(FAULTS[name][1]+":"))
                    self.assertEqual(item["observed"]+item["missing"], 16)
                    continue
                self.assertEqual(item["unresolved"], name == "unknown")
                self.assertEqual(item["generated"], int(name == "generated"))
                self.assertEqual(set(item["checks"]), all_checks - set(item["waived"]))
                self.assertEqual(len(item["checks"]), 12 if name == "asynchronous" else 16)
                if name == "unknown":
                    self.assertNotIn("set_", item["sdc"])
                if name == "generated":
                    self.assertEqual(item["checks"]["request.2.max"]["capture_ns"], 30)
            self.assertEqual(result["runs"]["group_cut"]["missing"], 8)
            self.assertEqual(result["runs"]["ignored_q"]["observed"], 16)
            self.assertEqual(result["runs"]["second_stage"]["missing"], 6)
