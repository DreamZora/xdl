from hashlib import sha256
import json
from unittest import TestCase

from xumi_tools.project.manifest import digest
from . import (CLOCKS, HERE, INPUTS, NUMBERS, SOURCE, STATE, Trial,
               account, check_prefix, compare, trials)
from .__main__ import inventory


class Histories(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())

    def test_exact_inputs(self):
        rows = "".join(str(int(i == 0))+"".join(str(event[p]) for p in INPUTS)+"\n"
                       for trial in trials() for i, event in enumerate(trial.events()))
        self.assertEqual(self.archive["events_sha256"], sha256(rows.encode()).hexdigest())
        self.assertEqual(self.archive["source"], digest(SOURCE))
        self.assertEqual(self.archive["trials"], len(list(trials())))
        self.assertEqual(self.archive["events"], len(rows.splitlines()))
        self.assertEqual(len(rows.splitlines()), 12576)
        self.assertEqual(set(self.archive["files"]), {"v", "sv", "rtlil", "gates"})
        self.assertEqual(self.archive["state_order"], list(STATE))

    def test_boundary_and_held_high(self):
        # Use the before-edge pins. A high plateau does not retrigger. Clearing
        # RX state with pending still high must not undo the side effect.
        rows = [dict(zip(INPUTS, bits, strict=True)) for bits in [
            (0, 0, 0, 0, 1, 0), (1, 0, 0, 0, 1, 0), (1, 0, 0, 0, 1, 0),
            (0, 0, 0, 0, 0, 1), (0, 1, 0, 0, 0, 1), (0, 1, 0, 0, 0, 1),
            (0, 0, 0, 1, 0, 1), (0, 1, 0, 1, 0, 1)]]
        pins = ["10", "10", "00", "01", "01", "00", "01", "00"]
        self.assertEqual(list(account(rows, pins)), [(0, 0)]+[(1, 0)]*3+[(1, 1)]*4)
        pins[3] = "0x"
        with self.assertRaisesRegex(ValueError, "unknown delivery"):
            list(account(rows, pins))

    def test_effects(self):
        pairs = self.archive["pairs"]
        self.assertEqual(len(pairs), 8)
        for n in NUMBERS:
            stop, sample = pairs[f"stopped{n}"], pairs[f"sampled{n}"]
            for row in stop, sample:
                self.assertEqual(row["effects"], [n-1, n])
                self.assertEqual(row["final_effects"], [n-1+n%2, n+n%2])
            self.assertEqual(stop["state"], ["100000" if n % 2 else "000011"] * 2)
            self.assertEqual(stop["first_ready"], [0, 0])
            self.assertEqual(sample["first_ready"], [0, 1])
            self.assertEqual(sample["state"][0], stop["state"][0])
            self.assertEqual(int(sample["state"][0], 2) ^ int(sample["state"][1], 2), 2)
            self.assertEqual(sample["recovery_event"], stop["recovery_event"]+4)

    def test_probe_digest(self):
        # Reconstruct the first resumed edge analytically. No prior pending
        # event can be taken, nor can TX accept another item before this edge.
        expect = {}
        for n in (1, 2):
            out = []
            for mask in range(64):
                bits = tuple(int(b) for b in f"{mask:06b}")
                tx, rx, tx_rst, rx_rst, _, _ = bits
                req = n%2 if not (tx and tx_rst) else 0
                meta = n%2 if rx and not rx_rst else 0
                sampled = (1-n%2) if not tx else 0
                confirmed = (1-n%2) if not (tx and tx_rst) else 0
                state = f"{req}{meta}00{sampled}{confirmed}"
                out.append((bits, (f"{int(req == confirmed)}0", state)))
            expect[str(n)] = out
            self.assertEqual(self.archive["next_states"][str(n)], len({state for _, state in out}))
        self.assertEqual(self.archive["probes_per_state"], 64)
        digest = sha256((json.dumps(expect, indent=2)+"\n").encode()).hexdigest()
        self.assertEqual(digest, self.archive["probes_sha256"])

    def test_reject_hidden_distinction(self):
        a = [("00", "100000", 1, 0)]*24
        b = a.copy()
        b[12] = ("00", "100010", 1, 0)
        with self.assertRaisesRegex(ValueError, "retained evidence"):
            check_prefix(Trial(1, 1), a, b, 23)
        with self.assertRaisesRegex(ValueError, "distinguishable histories"):
            compare((23, "100000", 0, a), (23, "100010", 1, b), False)
        with self.assertRaisesRegex(ValueError, "missing effect"):
            compare((23, "100000", 0, a), (23, "100000", 0, a), False)

    def test_register_inventory(self):
        names = {key: {"bits": [n]} for n, key in enumerate((*STATE, "tx_clk", "rx_clk"), 2)}
        cells = {q: dict(type="$_SDFF_PP0_", connections=dict(Q=names[q]["bits"], C=names[clk+"_clk"]["bits"]))
                 for q, clk in zip(STATE, CLOCKS, strict=True)}
        net = dict(modules=dict(Toggle=dict(netnames=names, cells=cells)))
        inventory(net)
        cells["record"] = dict(type="$_DFF_P_")
        with self.assertRaisesRegex(ValueError, "unexpected cell"):
            inventory(net)
        del cells["record"]
        cells["ack"]["connections"]["C"] = names["tx_clk"]["bits"]
        with self.assertRaisesRegex(ValueError, "wrong Q or clock"):
            inventory(net)
