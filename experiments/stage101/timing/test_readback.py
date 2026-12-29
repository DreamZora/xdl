"""Guard actual SG13G2/OpenSTA readback at the six-decimal alias boundary."""
import unittest

from extensions.ihp.sg13g2_v131.engine.timing import readback


class Readback(unittest.TestCase):
    clocks = {"tx_clk": dict(period="10", rising="0", falling="5")}
    settings = dict(input_transition_ns="0.1", output_load_pf="0.05")
    ports = {"offer": dict(direction="input", min="0.1", max="0.2", clock="tx_clk"),
             "ready": dict(direction="output", min="-0.05", max="0.15", clock="tx_clk")}
    sample = """current_design EventMeter
create_clock -name tx_clk -period 10.000000000000 -waveform {0.000000000000 5.000000000000} [get_ports {tx_clk}]
set_input_delay 0.099999994040 -clock [get_clocks {tx_clk}] -min -add_delay [get_ports {offer}]
set_input_delay 0.199999988079 -clock [get_clocks {tx_clk}] -max -add_delay [get_ports {offer}]
set_output_delay -0.049999997020 -clock [get_clocks {tx_clk}] -min -add_delay [get_ports {ready}]
set_output_delay 0.150000005960 -clock [get_clocks {tx_clk}] -max -add_delay [get_ports {ready}]
set_load -pin_load 0.050000000745 [get_ports {ready}]
set_input_transition 0.099999994040 [get_ports {offer}]
"""

    def test_readback_aliases_and_duplicate_commands(self):
        readback.check(self.sample, "EventMeter", self.clocks, self.ports, self.settings)
        for field, replacement in (("5.000000000000", "5.000000476837"),
                                   ("0.199999988079", "0.200000107288"),
                                   ("-0.049999997020", "-0.050000101328"),
                                   ("0.050000000745", "0.050000101328"),
                                   ("0.099999994040", "0.100000098348")):
            self.assertEqual(format(float(field), ".6f"), format(float(replacement), ".6f"))
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "E_SDC.*(offer|ready|tx_clk)"):
                readback.check(self.sample.replace(field, replacement, 1),
                               "EventMeter", self.clocks, self.ports, self.settings)
        with self.assertRaisesRegex(ValueError, "E_SDC.*unexpected.*set_input_transition"):
            readback.check(self.sample + self.sample.splitlines()[-1], "EventMeter",
                           self.clocks, self.ports, self.settings)
