from dataclasses import replace
import unittest

from .dump_ir import module_ir
from .frontend import compile_source
from .project import Project
from .verify_ir import verify
from .verify_rtl import ROOT


SOURCE = (ROOT / "examples/storage/ram.xum").read_text()


class MemoryTests(unittest.TestCase):
    def test_read_latency_address_width_and_mask(self):
        for mode in ("read_now", "read_old", "read_new"):
            text = SOURCE.replace("read_old", mode)
            if mode == "read_now":
                text = text.replace("raddr, re)", "raddr)").replace("we, mask)", "we)")
            for depth, bits in [(1, 1), (5, 3), (8, 3), (9, 4)]:
                with self.subTest(mode=mode, depth=depth):
                    d = compile_source(text, {"D": depth})
                    ir = module_ir(d, "ram.xum")
                    ram = ir["memories"]["cells"]
                    self.assertEqual((ram["depth"], ram["address_width"]), (depth, bits))
                    self.assertEqual(ir["signals"]["result"]["domain"], ram["domain"])
                    self.assertEqual(ram["read"]["latency"], int(mode != "read_now"))
                    self.assertEqual(ram["read"]["mode"], mode)
                    for field in ("read", "write"):
                        node = ir["nodes"][ram[field]["address"]]
                        self.assertEqual(node["signal"], field[0] + "addr")
                    mask = ram["write"]["mask"]
                    if mode == "read_now":
                        self.assertIsNone(mask)
                    else:
                        self.assertEqual(ir["nodes"][mask]["signal"], "mask")

    def test_reject_invalid_ports(self):
        for before, after, code in (
            ("depth D", "depth 0", "E_RAM"),
            ("rising", "both", "E_RAM"),
            ("cells: uint[W]", "cells: bit", "E_RAM"),
            ("read_old", "read_maybe", "E_RAM"),
            ("read_old(cells, raddr", "read_old(cells, wdata", "E_TYPE"),
            ("we, mask)", "we, re)", "E_TYPE"),
            ("write cells(waddr, wdata, we, mask)", "", "E_RAM"),
            ("write cells", "port dup = read_now(cells, raddr) write cells", "E_RAM"),
            ("drive q", "write cells(waddr, wdata, we) drive q", "E_RAM"),
            ("result =", "q =", "E_DUP"),
        ):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(SOURCE.replace(before, after))

    def test_ir_rechecks_operands(self):
        d = compile_source(SOURCE)
        ram = d.memories["cells"]
        r, w = ram.read, ram.write
        for broken in (replace(ram, domain="missing"), replace(ram, write=None),
                       replace(ram, width=True), replace(ram, depth=1.0),
                       replace(ram, read=replace(r, mode="read_now")),
                       replace(ram, write=replace(w, mask=w.enable)),
                       replace(ram, read=replace(r, address=w.data))):
            d.memories["cells"] = broken
            with self.assertRaisesRegex(ValueError, "E_IR"):
                verify(d)

    def test_ir_rejects_a_wire_shadowing_a_storage_declaration(self):
        for name in ("result", "cells"):
            d = compile_source(SOURCE)
            d.wires[name] = d.memories["cells"].write.data
            with self.assertRaisesRegex(ValueError, "E_IR"):
                verify(d)

    def test_active_edge_and_no_reset(self):
        d = compile_source("""module NoReset(in clk: clock, in we: bit @d, out q: uint[1] @d) {
            domain d = falling(clk) reset none
            sync d {
                ram cells: uint[1] depth 1
                port word = read_old(cells, 0, 1)
                write cells(0, 1, we)
                drive q = word
            }
        }""")
        self.assertEqual(d.rtl().count("always @(negedge clk)"), 2)
        self.assertNotIn("else", d.rtl())

    def test_named_domain_cannot_borrow_a_port(self):
        text = """module Crossing(in a: clock, in b: clock, out q: uint[1] @reader) {
            domain writer = rising(a) reset none
            domain reader = falling(b) reset none
            sync writer {
                ram cells: uint[1] depth 2
                port word = read_now(cells, 0)
                write cells(1, 0, 1)
            }
            sync reader { drive q = word }
        }"""
        with self.assertRaisesRegex(ValueError, "E_CDC.*word"):
            compile_source(text)
        with self.assertRaisesRegex(ValueError, "E_CDC.*cells"):
            compile_source(text.replace("drive q = word", "port x = read_now(cells, 1) drive q = x"))

    def test_collision_edit_invalidates_caller_even_with_same_signature(self):
        wrapper = """module Top(in clk: clock, in rst: bit, out q: uint[8]) {
            sync rising(clk) reset high(rst) {
                inst u = Ram(clk = clk, rst = rst, re = 1, raddr = 0,
                             we = 1, waddr = 0, wdata = 15, mask = 255)
                drive q = u.q
            }
        }"""
        project = Project()
        first = None
        for mode in ("read_old", "read_new", "read_old"):
            sources = {"top": wrapper, "ram": SOURCE.replace("read_old", mode)}
            hot = project.build(sources, "Top")
            cold = Project().build(sources, "Top")
            self.assertEqual((hot.rtl(), hot.ir()), (cold.rtl(), cold.ir()))
            self.assertEqual(len(hot.rebuilt), 2)
            if first is None:
                first = hot
            self.assertEqual(hot.signature(), first.signature())
            self.assertEqual(hot.rtl() == first.rtl(), mode == "read_old")
            self.assertEqual(len(project.build(sources, "Top").reused), 2)
