import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.topology import Layout, RuntimeIndex, Source, origin, pack, repeat


class StaticTests(unittest.TestCase):
    def test_layout(self):
        shape = Layout((4, 3, 1), 8, offset=5)
        self.assertEqual(shape.bits, 64)
        self.assertEqual(shape.at("x", 1, 0), "slice(x, 44, 37)")
        self.assertEqual(shape.at("x", 2, 0), "slice(x, 68, 61)")
        reverse = Layout((4, 3, 1), 8, "msb", 5)
        self.assertEqual(reverse.at("x", 1, 0), "slice(x, 36, 29)")
        self.assertEqual(reverse.at("x", 2, 0), "slice(x, 12, 5)")
        self.assertEqual(Layout((1,)).at("bits", 0, 0), "bit_at(bits, 0)")
        for layout in (shape, reverse):
            bits = [layout.lsb(i, j) + k for i in repeat(3)
                    for j in layout.columns(i) for k in range(8)]
            self.assertEqual(sorted(bits), list(range(5, 69)))

    def test_only_static(self):
        shape = Layout((4, 3))
        for value in (-1, True, 0.0, "index", RuntimeIndex("slot", 2)):
            for fn in (repeat, lambda v: Layout((1, v)), lambda v: Layout((1,), v),
                       lambda v: Layout((1,), offset=v), shape.columns,
                       lambda v: shape.lsb(1, v), lambda v: RuntimeIndex("slot", v)):
                with self.subTest(value=value, fn=fn), self.assertRaises(ValueError):
                    fn(value)
        for fn in (lambda: repeat(0), lambda: Layout(()), lambda: Layout((3, 0)),
                   lambda: Layout((1,), first="native"), lambda: shape.lsb(1, 3),
                   lambda: shape.lsb(2, 0)):
            with self.assertRaises(ValueError):
                fn()

    def test_explicit_selection(self):
        idx = RuntimeIndex("slot", 2)
        self.assertEqual(idx.valid(4), "1")
        self.assertEqual(idx.valid(3), "(slot < 3)")
        self.assertEqual(idx.select(["a", "b", "c", "d"]),
                         "slot == 0 ? a : slot == 1 ? b : slot == 2 ? c : d")
        self.assertEqual(idx.select(["a", "b", "c"], default="0"),
                         "slot == 0 ? a : slot == 1 ? b : slot == 2 ? c : 0")
        self.assertEqual(pack(["x"]), "x")
        self.assertEqual(pack(["x", "y", "z"]), "cat(cat(z, y), x)")
        for fn in (lambda: idx.select(["x", "y", "z"]), lambda: idx.select(["x"]*5),
                   lambda: idx.select(["x"], default=""), lambda: idx.select("abcd"),
                   lambda: RuntimeIndex("a < b", 1), lambda: pack([])):
            with self.assertRaises(ValueError):
                fn()

    def test_origins(self):
        source = Source()
        for i in repeat(3):
            source.emit(f"// item {i}\nlet a{i} = x", "item", i)
        with self.assertRaisesRegex(ValueError, "E_DUPLICATE"):
            source.emit("let a2 = y", "item", 2)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Top.xum"
            source.write(path)
            result = origin(path, 6)
            self.assertEqual(result["coordinate"], [2])
            self.assertEqual(result["start"], 5)
            self.assertIn("source.emit(", Path(result["template"]).read_text().splitlines()[result["line"] - 1])
            for n in (0, 7, True):
                with self.assertRaisesRegex(ValueError, "E_ORIGIN"):
                    origin(path, n)
            path.write_text("// drift\n" + source.render())
            with self.assertRaisesRegex(ValueError, "E_STALE"):
                origin(path, 4)
            source.write(path)
            sidecar = path.with_name("Top.xum.json")
            data = json.loads(sidecar.read_bytes())
            data["templates"][result["template"]] = "stale"
            sidecar.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "E_STALE"):
                origin(path, 4)
