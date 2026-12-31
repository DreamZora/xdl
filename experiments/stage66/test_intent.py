"""Check the timing reader's module/project dispatch, not physical timing."""
from unittest import TestCase

from extensions.ice40.ram.timing import intent


class TimingInput(TestCase):
    def setUp(self):
        self.top = dict(
            format="xumi-ir-v1", module="log", latch=False,
            domains={"main": dict(edge="rising", reset=None, clock="clk")},
            memories={"store": dict(kind="ram", domain="main", width=16, depth=256,
                                     read=dict(mode="read_old"))},
            signals={"clk": dict(role="input", width=1, port_role="clock")},
        )
        self.timing = dict(
            module="log", sta="not_run", unconstrained_clocks=[], unconstrained_io=[],
            exceptions=[], requirements=[], io_budgets=[],
            clocks=[dict(port="clk", default_waveform=True, direction="input",
                         period_ns="40", frequency_hz="25000000", rise_ns="0",
                         declared_at=dict(line=1, column=1))],
        )

    def test_module_and_project(self):
        for version in (1, 2):
            unit = dict(self.top, format=f"xumi-ir-v{version}")
            project = dict(format=f"xumi-project-v{version}", top="log",
                           definitions={"log": unit, "leaf": dict(self.top, module="leaf")})
            self.assertEqual(intent(unit, self.timing), intent(project, self.timing))
            self.assertEqual(intent(unit, self.timing)["periods"], {"clk": 40000})
            project["definitions"]["leaf"]["latch"] = True
            with self.assertRaisesRegex(ValueError, "rising edges"):
                intent(project, self.timing)

    def test_no_implicit_conversion(self):
        with self.assertRaisesRegex(ValueError, "IR"):
            intent(dict(self.top, format="xumi-ir-unknown"), self.timing)
        with self.assertRaisesRegex(ValueError, "timing constraints"):
            intent(self.top, dict(self.timing, module="other"))
