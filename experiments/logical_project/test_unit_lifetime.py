"""The manifest closure is ordered and must not extend a snapshot's lifetime."""
import gc
from pathlib import Path
import sys
import unittest
from weakref import ref

from xumi_tools.project.manifest import Project


def package(name, *children):
    return Project(manifest=Path(name, "xumi.toml"), name=name, version=None, top=name,
                   source=Path(name, name+".xum"), local_libs=(), timing=(), params={},
                   tests={}, dependencies={p.name: p for p in children}, target=None, target_files=())


class UnitLifetime(unittest.TestCase):
    def test_diamond_and_independent_results(self):
        common = package("common")
        later = package("later", common)
        earlier = package("earlier", common)
        root = package("root", later, earlier)
        first = root.units()
        self.assertEqual(list(first), ["common", "later", "earlier", "root"])
        self.assertIs(first["common"], common)
        first.clear()
        self.assertEqual(list(root.units()), ["common", "later", "earlier", "root"])
        self.assertEqual(list(earlier.units()), ["common", "earlier"])

    @unittest.skipUnless(sys.implementation.name == "cpython", "requires immediate reference counting")
    def test_walk_releases_projects_without_cyclic_collection(self):
        def traverse():
            leaf = package("leaf")
            root = package("root", package("wrapper", leaf))
            markers = [ref(p) for p in root.units().values()]
            self.assertTrue(all(marker() is not None for marker in markers))
            return markers

        enabled = gc.isenabled()
        gc.disable()
        try:
            previous = traverse()
            self.assertTrue(all(marker() is None for marker in previous))
        finally:
            if enabled:
                gc.enable()
