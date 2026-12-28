"""Offline checks of the scheduling algorithm, structural safeguards and archive."""
import json
import unittest

from ..stage7d.measure import digest
from . import CLOCKS, DATA, LINK, NAMES, OWNERS, PORTS, RESETS, WIDTH, Circuit
from .__main__ import EXAMPLES, HERE, SOURCES
from .closure import complete, delivered_all, progress, rounds


def fixture():
    # A skeleton with all Qs and pins present; no behavioral checks depend on it.
    q = list(range(100, 100+len(NAMES)))
    wires, cells, ports = {}, {}, {}
    for i, name in enumerate(PORTS, 2):
        ports[name] = dict(direction="input" if name in DATA+CLOCKS+RESETS else "output", bits=[i])
    for key, offset in (("queued", 0), ("sent", WIDTH), ("received", WIDTH+3)):
        ports[key]["bits"] = q[offset:offset+PORTS[key]]
    for key in ("pending", "ready", "rx_busy", "tx_busy"):
        ports[key]["bits"] = ["0"]
    for i, (name, owner) in enumerate(zip(NAMES, OWNERS, strict=True)):
        wires.setdefault(name, dict(bits=[]))["bits"].append(q[i])
        cells[i] = dict(type="$_DFF_P_", connections=dict(
            C=ports[CLOCKS[owner == "R"]]["bits"], D=["0"], Q=[q[i]]))
    return dict(ports=ports, cells=cells, netnames=wires)


class Safety(unittest.TestCase):
    def test_clock_discipline(self):
        dut = fixture()
        self.assertEqual(len(Circuit(dut).q), 28)
        dut["cells"][0]["connections"]["C"] = dut["ports"]["rx_clk"]["bits"]
        with self.assertRaisesRegex(ValueError, "wrong active clock"):
            Circuit(dut)
        dut = fixture()
        dut["cells"][0]["connections"]["D"] = dut["ports"]["tx_clk"]["bits"]
        with self.assertRaisesRegex(ValueError, "unknown pin"):
            Circuit(dut)

    def test_hidden_counter_dependency(self):
        dut = fixture()
        dut["cells"][0]["connections"]["D"] = [dut["ports"]["received"]["bits"][2]]
        with self.assertRaisesRegex(ValueError, "feed back"):
            Circuit(dut).evaluate(0)

    def test_distinct_targets(self):
        for s in (0, LINK):
            self.assertTrue(complete(s))
            self.assertTrue(delivered_all(s))
            self.assertFalse(delivered_all(s | 3))
        self.assertTrue(delivered_all(15 << 2))  # ack flipped, confirmed still old
        self.assertFalse(complete(15 << 2))
        self.assertFalse(delivered_all(7 << 2))

    def test_minimal_rounds_with_repeated_first_clock(self):
        # TX alone revisits 2 after passing 3. All continuations through
        # either RX or BOTH must survive, including paths longer than two.
        drain = {1: [1, 2, 1, 0], 2: [2, 3, 4, 5], 3: [3, 2, 6, 7]}
        self.assertEqual(list(rounds(drain, 1)), [(0, [3]), (4, [1, 2]), (5, [1, 3]),
            (6, [1, 1, 2]), (7, [1, 1, 3]), (2, [2, 1]), (0, [2, 3])])

    def test_fair_cycle_without_simultaneous_fixed_point(self):
        drain = {1: [1, 1, 1, 2], 2: [2, 2, 2, 1]}
        with self.assertRaisesRegex(ValueError, "fair cycle"):
            progress(dict(parents={}, drain=drain))

    def test_nonabsorbing_terminal(self):
        with self.assertRaisesRegex(ValueError, "not absorbing"):
            progress(dict(parents={}, drain={0: [0, 1, 0, 0]}))

    def test_archive(self):
        report = json.loads((HERE/"results.json").read_bytes())
        r = report["original"]
        self.assertEqual(r["sources"], {path: digest(EXAMPLES/path) for path in SOURCES})
        self.assertEqual((r["cold_zero_bits"], r["counter_pairs"], r["states"]), (28, 64, 5804))
        self.assertEqual(r["control_edges"], r["states"]*16*4)
        for key in ("phase_", "outstanding_"):
            self.assertEqual(sum(n for k, n in r["visits"].items() if k.startswith(key)), r["states"])
        self.assertEqual([r["visits"][f"outstanding_{i}"] for i in range(5)],
                         [726, 1452, 1452, 1452, 722])
        self.assertEqual((r["delivery_rounds"], r["bound"]["worst"]), (36, 38))
        for limit, hist in [(36, r["delivery_histogram"]), (38, r["bound"]["histogram"])]:
            self.assertEqual(set(map(int, hist)), set(range(limit+1)))
            self.assertEqual(hist[str(limit)], 28)
            self.assertEqual(sum(hist.values()), r["states"])
        self.assertEqual(r["bound"]["rounds"], [[3]]*38)
        self.assertEqual(r["replay"]["events"], 3*(1+len(r["bound"]["prefix"])+38))
        for case, accepted, delivered in ((r, 4, 4), (r["no_rx"], 1, 0), (r["no_take"], 1, 0),
                                          (report["ghost"], 0, 1), (report["deadlock"], 4, 0)):
            replay = case["replay"]
            self.assertEqual((replay["accepted"], replay["delivered"]), (accepted, delivered))
        self.assertEqual(report["ghost"]["failure"], dict(error="queue", trace=[[5, 1]]))
        self.assertEqual(report["deadlock"]["failure"]["error"], "stuck")
        self.assertEqual(report["deadlock"]["failure"]["state"], report["deadlock"]["replay"]["last"])
