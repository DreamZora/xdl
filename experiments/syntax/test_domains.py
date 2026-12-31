import unittest

from .frontend import compile_source
from .verify_rtl import ROOT


class DomainTests(unittest.TestCase):
    source = (ROOT / "examples/clocks/phases.xum").read_text()

    def reject(self, text, code):
        with self.assertRaisesRegex(ValueError, code):
            compile_source(text)

    def test_two_edges_two_states(self):
        d = compile_source(self.source)
        self.assertEqual(d.owners["first"], "up")
        self.assertEqual(d.owners["second"], "down")
        self.assertEqual(d.domains["down"].edge, "falling")
        self.assertEqual(d.initial, {})

    def test_invalid_controls(self):
        for old, new, code in [
            ("rising(clk)", "rising(a)", "E_CLOCK"),
            ("first = a", "first = clk", "E_CLOCK"),
            ("first: bit", "first: bit = 0", "E_RESET"),
            ("sync down", "sync up", "E_DOMAIN"),
            ("a: bit @up", "a: bit", "E_DOMAIN"),
            ("b_q: bit @down", "b_q: bit @wrong", "E_DOMAIN"),
            ("next second", "next first", "E_CDC"),
            ("drive b_q", "drive a_q", "E_CDC"),
        ]:
            with self.subTest(new=new):
                self.reject(self.source.replace(old, new), code)

    def test_cannot_hide_crossing(self):
        source = self.source.replace("next first", "let alias = !first next first")
        for expr in ("first", "a", "alias", "!alias", "b & alias", "alias ? 1 : 0",
                     "bit_at(cat(b, alias), 0)", "slice(cat(alias, b), 0, 0) == 0"):
            with self.subTest(expr=expr):
                self.reject(source.replace("second = b", "second = " + expr),
                            "E_CDC.*belongs to up, accessed from down")

    def test_reset_is_control(self):
        source = self.source.replace("in clk:", "in rst: reset, in clk:")
        source = source.replace("reset none", "reset sync low(rst)", 1)
        source = source.replace("reg first: bit", "reg first: bit = 0")
        self.assertFalse(compile_source(source).domains["up"].active_high)
        self.reject(source.replace("first = a", "first = rst"), "E_RESET")
        self.reject(source.replace("reset none", "reset sync low(rst)"), "E_RESET")

    bridge = (ROOT / "examples/clocks/level.xum").read_text()

    def test_deferred_level_source(self):
        header, body = self.bridge.split("    sync src")
        src, dst = body.split("    sync dst")
        reverse = header + "    sync dst" + dst.rstrip()[:-1] + "    sync src" + src + "}"
        for text in (self.bridge, reverse):
            d = compile_source(text)
            self.assertEqual(d.async_regs, {"sampled", "xumi$sampled$meta"})
            bridge = d.synchronizers["sampled"]
            self.assertEqual((bridge.source, bridge.meta), ("held", "xumi$sampled$meta"))
            self.assertEqual(d.updates["sampled"].value, bridge.meta)
            self.assertEqual(d.updates[bridge.meta].value, "held")
            self.assertTrue(d.domains["dst"].async_sync)

    def test_async_input(self):
        text = self.source.replace("a: bit @up", "a: bit @async")
        self.reject(text, "E_CDC")
        text = text.replace("next first = a", "sync_level clean = a next first = clean")
        d = compile_source(text)
        self.assertEqual(d.initial, {})
        self.assertIn("clean", d.async_regs)
        self.reject(text.replace("a: bit", "a: uint[1]"), "E_DOMAIN")
        self.reject(text.replace("rising(clk)", "both(clk)"), "E_CDC")
        self.reject(text.replace("clean = a", "clean = first"), "E_CDC")
        self.reject(text.replace("clean = a", "clean = a sync_level other = a"), "E_CDC")

    def test_illegal_sources(self):
        original = self.bridge.replace("next held", "let alias = !held next held")
        for src in ("data_in", "alias", "sampled", "rst_src", "clk_dst", "missing"):
            with self.subTest(src=src):
                self.reject(original.replace("sampled = held", "sampled = " + src), "E_CDC")
        for width in (1, 8):
            text = self.bridge.replace("bit @src", f"uint[{width}] @src")
            self.reject(text.replace("held: bit", f"held: uint[{width}]"), "E_CDC")

    def test_reset_release_independent_of_data_crossing(self):
        same = self.bridge.replace("sync high(rst_src)", "async_sync low(rst_dst_n)")
        self.assertEqual(compile_source(same).rtl().count("reg [1:0]"), 2)
        self.reject(same.replace("seen_out = sampled", "seen_out = held"), "E_CDC")
        self.reject(same.replace("low(rst_dst_n)", "high(rst_dst_n)", 1), "E_RESET")
        self.reject(same.replace("falling(clk_dst)", "rising(clk_src)"), "E_RESET")
        self.reject(same.replace("falling(clk_dst)", "both(clk_dst)"), "E_RESET")
        high = same.replace("low(rst_dst_n)", "high(rst_dst_n)")
        self.assertIn("posedge clk_src or posedge rst_dst_n", compile_source(high).rtl())
