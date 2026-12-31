from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.topology import RuntimeIndex, origin

from ..irq_scale import generate as original
from ..round3.allocator import SOURCE
from .generate import allocator, bank, interrupt_project, tree


class ProjectTests(unittest.TestCase):
    def test_unequal(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "Allocator.xum"
            allocator().write(path)
            self.assertEqual(path.read_bytes(), SOURCE.read_bytes())
            for line, coord in enumerate(((0, 0), (0, 1), (0, 2), (0, 3), (1, 0), (1, 1), (1, 2)), 26):
                result = origin(path, line)
                self.assertEqual(result["role"], "held")
                self.assertEqual(result["coordinate"], list(coord))
            for row in (0, 1):
                for base, role in ((12, "tags"), (24, "read"), (33, "write")):
                    result = origin(path, base + row)
                    self.assertEqual((result["role"], result["coordinate"]), (role, [row]))

    def test_groups(self):
        self.assertEqual(bank().render(), original.bank())
        for groups in range(1, 33):
            self.assertEqual(tree(groups).render(), original.tree(groups))
        for groups in (0, 33, True, "bank", RuntimeIndex("bank", 5)):
            with self.assertRaises(ValueError):
                tree(groups)

    def test_hierarchy(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            interrupt_project(folder, 3)
            for filename, line, role, coordinate in (("IrqTree.xum", 25, "group", [1]),
                                                      ("IrqBank.xum", 97, "line", [27])):
                point = origin(folder / filename, line)
                self.assertEqual((point["role"], point["coordinate"]), (role, coordinate))
                self.assertLessEqual(point["start"], line)
                self.assertGreaterEqual(point["end"], line)
