"""Offline checks of cold evidence, timing monitor, schedules and negative cases."""
import json
import unittest

from ..stage7d.measure import digest
from . import Circuit, HERE, SOURCE, TX, RX, WIDTHS, CLOCKS, DATA, RESETS, LEVELS
from .reach import (BOTH, DRAIN, EXECUTE, GIVE_UP, LOST, OFFER, PREPARE,
                    PUBLISH, REPLY, START, TAKE, WAIT0, WAIT1, advance, observe, progress)


def skeleton():
    ports, wires, cells = {}, {}, {}
    for i, (name, width) in enumerate(WIDTHS.items(), 1):
        direction = "input" if name in DATA+CLOCKS+RESETS else "output"
        ports[name] = dict(direction=direction, bits=[i] if name not in LEVELS else ["0"])
    for domain, clock in ((TX, "tx_clk"), (RX, "rx_clk")):
        for name in domain:
            bits = wires[name] = dict(bits=[])
            for i in range(3 if name in ("issued", "effects") else 1):
                pin = 100+len(cells)
                bits["bits"].append(pin)
                cells[pin] = dict(type="$_DFF_P_", connections=dict(C=ports[clock]["bits"], D=["0"], Q=[pin]))
    for src, dst in (("issued", "serial"), ("effects", "total")):
        ports[dst]["bits"] = wires[src]["bits"]
    return dict(ports=ports, netnames=wires, cells=cells)


class Proof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())

    def test_clock_and_observer(self):
        module = skeleton()
        self.assertEqual(len(Circuit(module).q), 15)
        module["cells"][100]["connections"]["C"] = module["ports"]["rx_clk"]["bits"]
        with self.assertRaisesRegex(ValueError, "wrong clock"):
            Circuit(module)
        module = skeleton()
        module["cells"][100]["connections"]["D"] = [module["ports"]["total"]["bits"][1]]
        with self.assertRaisesRegex(ValueError, "counter feedback"):
            Circuit(module)

    def test_racing_loss_and_release(self):
        for mode in (1, 2, 3):
            self.assertEqual(advance(mode, EXECUTE, LOST | TAKE, 1), EXECUTE)
            self.assertEqual(advance(mode, EXECUTE, LOST | TAKE, BOTH), PREPARE if mode == 1 else WAIT0)
            self.assertFalse(observe(mode, EXECUTE, LOST | TAKE)[2])
            self.assertEqual(advance(mode, PUBLISH, LOST, BOTH), PUBLISH if mode == 1 else WAIT1)
        for state in (WAIT0, WAIT1):
            self.assertEqual(advance(2, state, GIVE_UP, BOTH), state)
            self.assertEqual(advance(3, state, GIVE_UP | LOST, BOTH), state)
            self.assertEqual(advance(3, state, GIVE_UP, BOTH), REPLY)
            self.assertFalse(observe(3, state, GIVE_UP | LOST)[4])

    def test_single_request(self):
        for mode in (1, 2, 3):
            phase = advance(mode, 0, OFFER, 1)
            for index in range(1, 14):
                self.assertEqual(phase, index)
                self.assertEqual(observe(mode, phase, DRAIN), (0, 0, index == 4, 0, 0))
                phase = advance(mode, phase, DRAIN, BOTH)
            self.assertEqual(observe(mode, phase, DRAIN), (0, 1, 0, 0, 0))

    def test_fair_cycle(self):
        x, y = (10, 1), (20, 2)
        outcomes = {START: [START]*4, x: [x, x, y, y], y: [y, x, y, x]}
        with self.assertRaisesRegex(ValueError, "fair cycle"):
            progress(dict(drains={DRAIN: outcomes}), DRAIN)
        outcomes[x] = [x]*4
        with self.assertRaisesRegex(ValueError, "unexpected deadlock"):
            progress(dict(drains={DRAIN: outcomes}), DRAIN)

    def test_coverage(self):
        modes = self.report["modes"]
        for k, q, pairs, waiting in (("1", 112, 112, 0), ("2", 176, 176, 16), ("3", 1344, 1408, 128)):
            case = modes[k]
            c = case["coverage"]
            self.assertEqual(case["source"], digest(SOURCE))
            self.assertEqual(case["cold_zero_bits"], 15)
            self.assertEqual((c["states"], c["pairs"], c["planned"]), (q, pairs, 112))
            self.assertEqual(c["transitions"], pairs*32*4)
            self.assertGreater(min(c["serial_wrap"], c["total_wrap"]), 0)
            self.assertEqual(sum(c["phases"].values()), pairs)
            for check in ("drain", "authorized"):
                blocked = waiting if check == "drain" or k == "2" else 0
                b = case[check]["bound"]
                self.assertEqual(sum(b["stalled"].values()), blocked)
                self.assertEqual(sum(b["histogram"].values()), pairs-blocked)
                self.assertEqual((b["worst"], b["rounds"]), (13, [[BOTH]]*13))
                self.assertEqual(case[check]["replay"]["events"], 45)
        self.assertEqual(modes["3"]["authorized"]["bound"]["resolved"], {"9": 128})
        self.assertEqual(modes["2"]["stalled"]["outputs"]["uncertain"], 1)

    def test_equal_q_and_distinct_effects(self):
        pairs = self.report["modes"]["3"]["histories"]
        self.assertEqual(pairs["aliases"], 64)
        for suffix in ("", "_released"):
            a, b = pairs["before"+suffix], pairs["after"+suffix]
            self.assertEqual(a["final_q"], b["final_q"])
            self.assertEqual(a["outputs"], b["outputs"])
            self.assertEqual((a["effects"], b["effects"]), ([1], [2]))
            self.assertEqual(a["abandoned"], [1, 2] if suffix else [1])
            self.assertEqual(a["outputs"]["safe"], bool(suffix))

    def test_compiled_faults(self):
        faults = self.report["faults"]
        for case, signal, tick in (("forget", "effect", 8), ("resume", "uncertain", 6),
                                   ("automatic", "abandoned", 5), ("early_safe", "safe", 10)):
            record = faults[case]
            self.assertEqual(record["failure"]["error"], [signal])
            self.assertEqual(len(record["failure"]["trace"]), tick)
            self.assertEqual(record["replay"]["accepted"], 1)
        self.assertEqual(faults["forget"]["replay"]["effects"], [1, 1])
        self.assertEqual(faults["resume"]["replay"]["effects"], [1])
        self.assertEqual(faults["automatic"]["replay"]["abandoned"], [1])
