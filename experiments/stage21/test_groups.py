"""Check structural failures separately from topology and transaction failures."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.wiring.check import exports, verify
from .cases import FIRST, case, intent
from .emit import HERE, LINKS, End, Link, Shape, expand, render, stream, template
from .groups import verify_shape

COMPILER = Path(os.environ.get("XDL", "target/release/xdl"))


class Structural(unittest.TestCase):
    def test_archived_sources_and_shared_results(self):
        old = json.loads((HERE / "baseline.json").read_bytes())
        new = json.loads((HERE / "results.json").read_bytes())
        self.assertEqual(set(new["projects"]), set(LINKS))
        self.assertEqual(new["emitter_bytes"], (HERE / "emit.py").stat().st_size)
        for top, row in new["projects"].items():
            with self.subTest(top=top):
                spec, fixture, bits = case(top)
                self.assertEqual((row["samples"], row["bits"]), (len(fixture.vectors), bits))
                self.assertEqual(row["inputs"], {p.name: sha256(p.read_bytes()).hexdigest()
                                                 for p in spec.SOURCES})
                generated = render(template(top), expand(LINKS[top]))
                self.assertEqual(row["candidate"], sha256(generated.encode()).hexdigest())
                self.assertEqual(row["faults"]["first"], list(FIRST[top][1]))
                self.assertEqual(set(row["outputs"]), {"sv", "v", "rtlil", "gates"})
                for data in row["outputs"].values():
                    self.assertGreater(data.pop("cells"), 0)
                    self.assertGreater(data.pop("bytes"), 0)
                    self.assertGreater(data.pop("flops"), 0)
                if top == "Mac2":
                    trace = row.pop("library")["manifest"]["trace"]
                    self.assertEqual(trace["checked"], len(fixture.vectors))
                self.assertEqual(old["projects"][top], row)

    def test_static_parameters(self):
        for width in (False, True, -1, 0, "signal", 1.5):
            with self.subTest(width=width), self.assertRaisesRegex(ValueError, "static"):
                stream(width)
        self.assertEqual(stream(1).forward, dict(valid="bit", data="uint[1]"))

    def test_directions_are_disjoint(self):
        with self.assertRaisesRegex(ValueError, "two directions"):
            Shape("Pair", {"a": "bit"}, {"a": "bit"})
        for invalid in ("uint[0]", "clock", "reset"):
            with self.assertRaisesRegex(ValueError, "invalid field"):
                Shape("Pair", {"p": invalid}, {})

    def test_field_map_must_cover_the_shape(self):
        with self.assertRaisesRegex(ValueError, "missing or extra.*ready"):
            End("q", dict(valid="valid_out", data="data_out")).resolve(stream(8))
        with self.assertRaisesRegex(ValueError, "aliased pins"):
            End("q", dict(valid="x", data="y", ready="x")).resolve(stream(8))

    def test_multiple_drivers_and_missing_slot(self):
        link, = LINKS["Fabric"]
        with self.assertRaisesRegex(ValueError, "duplicate input driver"):
            expand([link, link])
        wires = expand([link])
        for text in ("{{core}}", "{{core}}{{pair}}{{pair}}", "{{core}}{{pair}}{{extra}}"):
            with self.assertRaisesRegex(ValueError, "input slot"):
                render(text, wires)

    def test_reused_stream(self):
        tx = expand(LINKS["RoundRobinTx"])
        fabric = expand(LINKS["Fabric"])
        self.assertEqual([w.kind for w in tx], ["bit", "uint[8]", "bit"] * 3)
        self.assertEqual([w.kind for w in fabric], ["bit", "uint[12]", "bit"])
        self.assertIn("bit_at(offers, 2)", render(template("Fabric"), fabric))


@unittest.skipUnless(COMPILER.is_file(), "build release or set XDL")
class Compiled(unittest.TestCase):
    def test_combinational_pin_is_data_even_without_domain(self):
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / "Pair.xdl"
            child = Path(tmp) / "Pass.xdl"
            child.write_text("module Pass(in d: bit, out q: bit) { drive q = d }")
            top.write_text("""module Pair(in d: bit, out q: bit) {
                inst a = Pass(d = d)
                inst b = Pass(d = a.q)
                drive q = b.q
            }""")
            link = Link(Shape("Pulse", dict(p="bit"), {}), End("a", dict(p="q")), End("b", dict(p="d")))
            wires = expand([link])
            ir, mapping = exports(COMPILER, top, [child])
            self.assertIn("b.d", verify_shape(wires, ir, mapping))

    def test_compiler_rejects_omitted_and_reversed_fields(self):
        source = render(template("Mac2"), expand(LINKS["Mac2"]))
        original = "act = first.act_out,"
        self.assertEqual(source.count(original), 1)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Mac2.xdl"
            libs = ["examples/mac/Mac1.xdl", "examples/mac/Mul8.xdl"]
            for text, reason in (("", "missing inputs"), ("act_out = first.act_out,", "no input")):
                path.write_text(source.replace(original, text))
                with self.assertRaisesRegex(ValueError, f"E_PORT:.*{reason}.*Mac2.second"):
                    exports(COMPILER, path, libs)

    def test_real_formals_and_same_width_alias(self):
        ir, mapping = exports(COMPILER, Path("examples/noc/Fabric.xdl"),
                              [Path("examples/noc/Merge.xdl"), Path("examples/noc/Slot.xdl")])
        wires = expand(LINKS["Fabric"])
        self.assertEqual(len(verify_shape(wires, ir, mapping)), 3)
        for wire, text in (
            (replace(wires[0], kind="uint[1]"), "expected data"),
            (replace(wires[0], target="core.packet"), "missing pin in inputs"),
            (replace(wires[0], target="core.rst"), "expected data"),
            (replace(wires[1], kind="uint[11]"), "expected data"),
        ):
            with self.subTest(wire=wire), self.assertRaisesRegex(ValueError, text):
                verify_shape([wire], ir, mapping)
        verify(intent("Fabric"), {}, ir, mapping)
        with self.assertRaisesRegex(ValueError, "take_right.*take_left"):
            verify_shape([replace(wires[2], source="core.take_right")], ir, mapping)
