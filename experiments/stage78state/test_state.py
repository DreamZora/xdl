"""Replay the independent model and discriminate missing gates from drive timing."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import hardware, oracle
from .__main__ import digest, encode, save_case

HERE = Path(__file__).resolve().parent


class StateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_text())

    def test_sources_and_vectors(self):
        self.assertEqual(self.data["compiler"], "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a")
        for source, expected in self.data["sources"].items():
            self.assertEqual(digest(HERE/Path(source).with_suffix(".xum")), expected)
        for key, rows in [("full", oracle.schedule()), ("reduced", oracle.edge_only())]:
            result = self.data[key]
            states, counts = oracle.reference(rows)
            self.assertEqual(result["counts"], counts)
            self.assertEqual(result["events"], len(rows))
            with TemporaryDirectory() as tmp:
                save_case(Path(tmp), rows, states)
                for name in ("inputs.jsonl", "expected.jsonl", "oracle.json"):
                    self.assertEqual(result["data"][name], digest(Path(tmp)/name))
            stream = []
            for i, state in enumerate(states, 1):
                after = {k: oracle.known_bits(w) for k, w in state.items()}
                stream.append(encode(dict(event=i, after=after)))
            stream.append(encode(dict(status="ok", events=i, checked=i, engine="interpreter")))
            self.assertEqual(result["data"]["actual.jsonl"], sha256(("\n".join(stream)+"\n").encode()).hexdigest())

    def test_bit_histories(self):
        states, counts = oracle.reference(oracle.schedule())
        self.assertEqual(counts, dict(both=23, rise=2, fall=2, idle=34, held_falls=5, assert_and_write=1,
                                      hold_with_write=1, partly_known=80))
        self.assertEqual(states[10], states[6])  # Read disabled during write.
        self.assertEqual(states[12]["old_q"], "101000110")
        self.assertEqual(states[16], dict(now_q="1x0x1x1x0", saved_q="xxxxxxxxx",
                                          old_q="xxxxxxxxx", new_q="1x1x1x1x1"))
        self.assertEqual(states[18]["saved_q"], states[16]["now_q"])
        self.assertEqual(states[23], dict(now_q="110011110", saved_q="000000000",
                                          old_q="000000000", new_q="000000000"))
        self.assertEqual(states[26]["old_q"], "111111111")
        self.assertEqual(set(states[33].values()), {"000000000"})
        self.assertEqual(set(states[35].values()), {"xxxxxxxxx"})
        self.assertEqual(states[-1], dict(now_q="010010011", saved_q="010010011",
                                           old_q="100001010", new_q="100001010"))
        with self.assertRaises(ValueError):
            hardware.first(states, states[:-1])
        zeroed = [{name: word.replace("x", "0") for name, word in row.items()} for row in states]
        self.assertEqual(hardware.first(states, zeroed)["event"], 1)

    def test_hardware_controls(self):
        for key, event, inputs in [("full", 24, oracle.schedule()), ("reduced", 9, oracle.edge_only())]:
            states, _ = oracle.reference(inputs)
            expected = "".join(str(i)+" "+" ".join(state[p] for p in oracle.OUTPUTS)+"\n"
                               for i, state in enumerate(states, 1))
            exact = sha256(expected.encode()).hexdigest()
            runs = self.data[key]["hardware"]
            self.assertEqual(set(runs), set(hardware.FORMATS))
            for fmt, record in runs.items():
                checks = record["runs"]
                self.assertEqual(len(checks), 6)
                for label, row in checks.items():
                    race = label == "atomic" and fmt in ("rtlil", "gates")
                    wrong = label in ("atomic_fault", "delta_fault") or race
                    bench = hardware.bench(inputs, label.split("_")[0])
                    self.assertEqual(row["bench"], sha256(bench.encode()).hexdigest())
                    self.assertEqual(row["trace"] != exact, wrong)
                    if wrong:
                        self.assertEqual(row["first"], dict(event=event, pin="now_q",
                                                            expected="110011110", observed="000000000"))
                    else:
                        self.assertIsNone(row["first"])

    def test_faults(self):
        info = self.data["full"]
        self.assertEqual({k: v["event"] for k, v in info["wrong"].items()}, {"mask": 17, "forward": 5})
        self.assertTrue(info["restored"])
        for label, code in dict(implicit="E_TARGET", binding="E_CLOCK", domain="E_CDC",
                                registered="E_RAM").items():
            self.assertIn(code, info["rejected"][label])
