import json
import unittest

from .dump_ir import dump_signature
from .frontend import compile_source
from .verify_rtl import ROOT


class SignatureTests(unittest.TestCase):
    def test_default_and_explicit_parameters(self):
        text = """module Gate[W: pos = 1, X: pos = W * 2](
            in a: uint[W], out y: bit) where W <= 16 { drive y = bit_at(a, 0) }"""
        sig = compile_source(text).signature()
        self.assertEqual(sig, compile_source(text, {"X": 2, "W": 1}).signature())
        self.assertEqual(sig.symbol, "Gate$W$1$X$2")
        obj = json.loads(dump_signature(sig, "gate.xdl"))
        self.assertEqual(obj["inputs"]["a"]["type"], "uint[1]")
        self.assertEqual(obj["outputs"]["y"]["type"], "bit")
        self.assertEqual(obj["constraints"][0]["text"], "W <= 16")
        self.assertNotIn("nodes", obj)

    def test_domain_contract(self):
        src = ROOT / "examples/clocks/level.xdl"
        sig = compile_source(src.read_text()).signature()
        obj = json.loads(dump_signature(sig, src))
        self.assertEqual(obj["inputs"]["clk_dst"]["type"], "clock")
        self.assertEqual(obj["outputs"]["seen_out"]["domain"], "dst")
        self.assertEqual(obj["domains"]["dst"]["edge"], "falling")
        self.assertEqual(obj["domains"]["dst"]["reset"]["mode"], "async_sync")
