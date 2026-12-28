"""Check the three sources, their instance state and every comparison target."""
from itertools import islice
import json
import unittest

from .__main__ import BENCH, CASES, FORMS, HERE, digest, events, vectors


class ProductHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / "results.json").read_bytes())
        cls.rows = cls.data["cases"]

    def test_inputs(self):
        self.assertEqual(self.data["sources"], {k: [digest(f) for f in files] for k, files in FORMS.items()})
        self.assertEqual(self.data["benches"], [digest(BENCH), digest(HERE.parent / "stage59source/cold.v")])
        self.assertEqual([(r["form"], r["mode"], r["stages"]) for r in self.rows], CASES)

    def test_state(self):
        prior = {}
        for row in self.rows:
            ir, n, mode, form = row["ir"], row["stages"], row["mode"], row["form"]
            regs = {"Product.x": 8, "Product.y": 8, "Product.p": 16}
            inst = {}
            if form == "generated":
                inst = {f"Product.delay$gen${i}": "Stage$W$16" for i in range(n)}
                regs.update({k+".word": 16 for k in inst})
            elif form == "packed":
                regs["Product.history"] = 16*n
            else:
                regs.update({"Product."+k: 16 for k in ("first", "second", "third")})
            self.assertEqual(ir, dict(definitions=1+bool(inst), registers=regs,
                                      instances=inst, state_bits=sum(regs.values())))
            cells = row["cells"].copy()
            self.assertEqual(cells.pop("$scopeinfo", 0), len(inst))
            self.assertEqual(cells.pop("$_DFF_P_"), n*16)
            self.assertEqual(cells.pop("$_SDFF_PP0_"), 32)
            self.assertEqual(sum(cells.values()), 354 if mode == 1 else 423)
            self.assertEqual(cells, prior.setdefault(mode, cells))

    def test_cold_and_exhaustive_history(self):
        refs = json.loads((HERE.parent / "stage59source/results.json").read_bytes())["cases"]
        packed = json.loads((HERE.parent / "stage59packed/results.json").read_bytes())["cases"]
        for row in self.rows:
            mode, n = row["mode"], row["stages"]
            index = 2*(mode-1) + n-2
            self.assertEqual(row["vectors"], refs[index]["vectors"])
            self.assertEqual(row["interpreter"], dict(engine="interpreter", status="ok", events=196703, checked=196702))
            self.assertEqual(row["cold"], ["0000"] + ["xxxx"]*n + ["0000"] + ["000a"]*(4-n))
            hw = row["hardware"]
            self.assertEqual(set(hw), {"sv", "v", "rtlil", "gates", "synth"})
            for result in hw.values():
                self.assertEqual(result["cold"], row["cold"])
                self.assertEqual(result["observations"], 196702)
            if row["form"] == "explicit":
                self.assertEqual({k: v for k, v in hw.items() if k != "synth"}, refs[index]["exports"])
            if row["form"] == "packed":
                self.assertEqual(hw["rtlil"]["export"], packed[index]["rtlil"])

    def test_first_differences(self):
        for row in self.rows:
            n, signed = row["stages"], row["mode"] == 2
            first = 40 + 3*n
            trial = list(events(islice(vectors(signed, n), 26)))
            self.assertNotEqual(trial[first-1][-1], 0)
            self.assertEqual(row["errors"]["clear"], [first, trial[first-1][-1], 0])
            self.assertEqual(row["errors"]["early"], [17+3*n, 0, 65505 if signed else 7905])
