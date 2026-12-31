"""Small synthetic checks independent of external EDA tools."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from . import contract, decode
from .models import active, models
from .paths import timing


EVENT = "negedge slow"
SPEC = dict(port="y", width=1, clock="slow", edge="negedge", frequency_hz=100000000,
            settings={"arch.type": "test"}, through=[],
            capture=dict(type="FF", output="Q", clock="C", data=["A", "B"], parameters={}))
ROUTE = dict(settings={"route": "1", "arch.type": "test", "target_freq": "100000000"},
             ports={"y": dict(direction="output", bits=[4])},
             netnames={"slow": dict(bits=[1])}, cells={
                 "launch": dict(type="FF", connections={"Q": [2], "C": [1]},
                                port_directions={"Q": "output", "C": "input"}),
                 "sink": dict(type="FF", parameters={}, connections={"Q": [4], "C": [1], "A": [2], "B": [2]},
                              port_directions={"Q": "output", "A": "input", "B": "input", "C": "input"})})
SRC, DST = dict(cell="launch", port="Q"), dict(cell="sink", port="A")


def segment(kind, delay, a, b):
    return {"type": kind, "delay": delay, "from": a, "to": b}


REPORT = dict(fmax={"slow": dict(achieved=100.0, constraint=100.0)},
              detailed_net_timings=[dict(driver="launch", port="Q", event=EVENT,
                                         endpoints=[dict(cell="sink", port=p, event=EVENT,
                                                         delay=[2, 4]) for p in "AB"])],
              critical_paths=[{"from": EVENT, "to": EVENT, "path": [
                  segment("clk-to-q", 2, SRC, SRC), segment("routing", 6, SRC, DST),
                  segment("setup", 2, DST, DST)]}])


class CoverageTest(TestCase):
    def test_all_pins_required(self):
        self.assertEqual(timing(SPEC, ROUTE, ROUTE, REPORT)["status"], "met")
        report = deepcopy(REPORT)
        report["detailed_net_timings"][0]["endpoints"][1]["event"] = "posedge slow"
        result = timing(SPEC, ROUTE, ROUTE, report)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["missing"], [dict(cell="sink", port="B")])
        report.pop("detailed_net_timings")
        self.assertEqual(timing(SPEC, ROUTE, ROUTE, report)["status"], "incomplete")
        self.assertEqual(timing(SPEC, ROUTE, ROUTE, {})["status"], "uncovered")

    def test_wrong_clock_driver_or_period(self):
        route = deepcopy(ROUTE)
        route["cells"]["sink"]["connections"]["C"] = [3]
        with self.assertRaisesRegex(ValueError, "capture register"):
            timing(SPEC, ROUTE, route, REPORT)
        report = deepcopy(REPORT)
        report["detailed_net_timings"][0]["driver"] = "sink"
        with self.assertRaisesRegex(ValueError, "wrong driver"):
            timing(SPEC, ROUTE, ROUTE, report)
        report = deepcopy(REPORT)
        report["fmax"]["slow"]["constraint"] = 10
        self.assertEqual(timing(SPEC, ROUTE, ROUTE, report)["status"], "wrong_frequency")
        report = deepcopy(REPORT)
        report["critical_paths"][0]["path"][0]["delay"] = 1
        with self.assertRaisesRegex(ValueError, "path sum"):
            timing(SPEC, ROUTE, ROUTE, report)

    def test_only_reachable_blackboxes(self):
        modules = {"T": dict(attributes={}, cells={"a": {"type": "P"}}),
                   "P": dict(attributes={"hdlname": "Original"}, cells={}),
                   "U": dict(attributes={"blackbox": "1"}, cells={})}
        self.assertEqual(active(modules, "T", {"Original": 1}), [])
        modules["P"]["cells"]["unknown"] = {"type": "U"}
        self.assertEqual(active(modules, "T", {"Original": 1}), ["U"])

    def test_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            decode('{"pins":2,"pins":1}')
        with self.assertRaisesRegex(ValueError, "invalid number"):
            decode('{"fmax":NaN}')
        with self.assertRaisesRegex(ValueError, "invalid fields"):
            contract(b'format="xumi-coverage-v1"')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = {"model": {"files": {"a.v": "0"*64}}}
            self.assertEqual(models(plan, root, b"", True)["status"], "missing_model")
            (root/"a.v").write_text("module A; endmodule")
            self.assertEqual(models(plan, root, b"", True)["status"], "model_mismatch")
