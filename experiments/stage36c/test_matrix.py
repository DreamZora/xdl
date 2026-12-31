"""Replay the cycle oracle and verify read-port evidence without the FPGA tools."""
from hashlib import sha256
import json
import unittest

from . import CASES, HERE, SOCKET, commands, compare, expected
from .__main__ import digest, READ, STEPS, SYNTH


def trace(mode, writes):
    rows = []
    for i, (_, pre, post) in enumerate(expected(mode, writes), 1):
        if pre is not None:
            rows.append(f"{i} P {pre:016b}")
        rows.append(f"{i} S {post:016b}")
    return "\n".join([*rows, f"END {i}", ""])


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_inputs(self):
        inputs = self.report["inputs"]
        for name in ("Ram.xum", "bench.sv", "data.hex"):
            self.assertEqual(inputs[name], digest(SOCKET/name))
        self.assertEqual(inputs["control.sv"], digest(HERE/"control.sv"))
        self.assertEqual(set(self.cases), {"-".join(c) for c in CASES})
        stimulus = "".join(" ".join(f"{v:x}" for v in pins.values())+"\n" for pins in commands())
        for label, case in self.cases.items():
            fmt = label.split("-")[-1]
            script = READ[fmt]+"; "+SYNTH+STEPS["mapped"]+"\n"
            self.assertEqual(case["sha256"]["mapped.ys"], sha256(script.encode()).hexdigest())
            self.assertEqual(case["sha256"]["stimulus.txt"], sha256(stimulus.encode()).hexdigest())

    def test_all_pins_including_last_word(self):
        image = [int(t, 16) for t in (SOCKET/"data.hex").read_text().splitlines()]
        self.assertEqual(len(image), 256)
        for mode, writes, fmt in CASES:
            data = list(expected(mode, writes))
            self.assertEqual([x[2] for x in data[1:257]], image)
            self.assertEqual([x[2] for x in data[263:265]], [0, 0x3567])
            cells, q = image.copy(), None
            for pins, before, after in data:
                self.assertEqual(q, before)
                w = pins["waddr"]
                r = pins["raddr"]
                if pins["rst"]:
                    q = 0
                else:
                    if pins["re"]:
                        q = cells[r]
                    if pins["we"]:
                        mask = 0xffff if writes == "whole" else pins["mask"]
                        cells[w] = (cells[w] & ~mask) | (pins["wdata"] & mask)
                        if pins["re"] and r == w and mode == "new":
                            q = cells[w]
                self.assertEqual(q, after)
            text = trace(mode, writes)
            case = self.cases[f"{mode}-{writes}-{fmt}"]
            self.assertEqual(compare(text, mode, writes), case["simulation"])
            self.assertEqual(case["sha256"]["pins.txt"], sha256(text.encode()).hexdigest())
            self.assertEqual(case["simulation"]["observed"], 2067)

    def test_wrong_same_address_policy_fails_at_first_conflict(self):
        for mode in ("new", "old"):
            for writes in ("mask", "whole"):
                text = trace(mode, writes)
                with self.assertRaisesRegex(ValueError, "258 S"):
                    compare(text, "old" if mode == "new" else "new", writes)

    def test_no_unknown_or_missing_cycle(self):
        text = trace("new", "mask")
        for bad in (text[:-9], text+"EXTRA", text.replace("1 S 0", "1 S x", 1)):
            with self.assertRaises(ValueError):
                compare(bad, "new", "mask")

    def test_mapped_cells_and_read_port(self):
        for mode, writes, fmt in CASES:
            case = self.cases[f"{mode}-{writes}-{fmt}"]
            cells = case["cells"]
            ff = sum(n for k, n in cells.items() if k.startswith("SB_DFF"))
            self.assertEqual(case["flops"], ff)
            coarse = case["coarse"]
            if fmt == "gates":
                self.assertEqual(case["early"], {"array_ff": 4096})
                self.assertEqual(coarse, case["early"])
                self.assertEqual(case["evidence"], [])
            else:
                self.assertEqual(coarse["write_ports"], 1)
                self.assertEqual(coarse["transparent"], int(mode == "new" and coarse["read_clocked"]))
                if coarse["read_clocked"]:
                    self.assertEqual(coarse["fanout"], [])
                    self.assertIn("merging output FF", case["evidence"][0])
                else:
                    self.assertEqual(case["early"]["fanout"], ["$and.A", "$mux.A"])
                    self.assertIn("no output FF", case["evidence"][0])
                    self.assertIn("256 $dff cells", case["evidence"][-1])
            block = fmt != "gates" and (mode == "old" or (writes == "whole" and fmt != "rtlil"))
            self.assertEqual(cells.get("SB_RAM40_4K", 0), int(block))
            self.assertEqual(coarse.get("read_clocked", False), block)
            self.assertEqual(ff, (73 if writes == "mask" else (18 if mode == "new" else 43))
                             if block else 4112)

    def test_control(self):
        base = self.cases["new-whole-sv"]
        changed = self.report["control"]
        self.assertNotEqual(base["sha256"]["source"], changed["sha256"]["source"])
        for k in ("mapped.ys", "stimulus.txt", "pins.txt"):
            self.assertEqual(base["sha256"][k], changed["sha256"][k])
        self.assertEqual(changed["flops"], 4112)
        self.assertEqual(changed["coarse"], self.cases["new-whole-rtlil"]["coarse"])
        self.assertEqual(changed["lane_probe"], "matched 16 inputs, at 1x11 direct=1 expanded=x")
