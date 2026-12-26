"""Keep bit identity, gate granularity and register independence observable."""
import unittest

from .scale import check_endpoints, state_bits


def two_banks():
    ports = {f"events{i}": dict(bits=list(range(32*i + 2, 32*i + 34))) for i in range(2)}
    groups = {f"group{i}": dict(connections=dict(events=ports[f"events{i}"]["bits"][:]))
              for i in range(2)}
    bits = {f"line{i}": dict(connections=dict(pulse=[i+2], pending=[i+34])) for i in range(32)}
    bank = dict(events=dict(bits=list(range(2, 34))), pending=dict(bits=list(range(34, 66))))
    return dict(IrqTree=dict(ports=ports, cells=groups), IrqBank=dict(ports=bank, cells=bits))


class Scale(unittest.TestCase):
    def test_group_swap(self):
        circuit = two_banks()
        check_endpoints(circuit, 2)
        groups = circuit["IrqTree"]["cells"]
        groups["group0"], groups["group1"] = groups["group1"], groups["group0"]
        with self.assertRaisesRegex(ValueError, "group0"):
            check_endpoints(circuit, 2)

    def test_pulse_and_readback(self):
        for pin in ("pulse", "pending"):
            bank = two_banks()
            lines = bank["IrqBank"]["cells"]
            lines["line27"]["connections"][pin] = lines["line28"]["connections"][pin]
            with self.assertRaisesRegex(ValueError, "line27"):
                check_endpoints(bank, 2)

    def test_duplicate_or_constant_state(self):
        circuit = dict(cells=dict(a=dict(type="$sdff", connections=dict(Q=[4, 5]))))
        state_bits(circuit, "rtlil", 2, raw=True)
        for bit in (4, "0"):
            circuit["cells"]["a"]["connections"]["Q"][1] = bit
            with self.assertRaisesRegex(ValueError, "independent register bits"):
                state_bits(circuit, "rtlil", 2, raw=True)

    def test_single_bit_gate_required(self):
        cell = dict(type="$_SDFF_PP0_", connections=dict(Q=[2], D=[3]))
        circuit = dict(cells=dict(a=cell))
        state_bits(circuit, "gates", 1, raw=True)
        cell["connections"]["D"].append(4)
        with self.assertRaisesRegex(ValueError, "multi-bit gate"):
            state_bits(circuit, "gates", 1, raw=True)
        cell["connections"]["D"].pop()
        cell["type"] = "$sdff"
        with self.assertRaisesRegex(ValueError, "unsupported cells"):
            state_bits(circuit, "gates", 1, raw=True)


if __name__ == "__main__":
    unittest.main()
