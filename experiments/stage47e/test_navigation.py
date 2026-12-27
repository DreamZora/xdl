from pathlib import Path
import shutil

from experiments.editor.test_server import LspClient, span


class Session(LspClient):
    def setUp(self):
        super().setUp()
        self.top = self.root / "Top.xdl"
        self.left = self.root / "left.xdl"
        self.right = self.root / "right.xdl"
        self.leaf = self.root / "Cell.xdl"
        self.index = self.root / "lib.xdl"
        self.body = 'module Cell(in d:bit,out q:bit){ drive q=d }\r\n'
        self.leaf.write_bytes(self.body.encode())
        self.right.write_bytes(self.body.encode())
        self.index.write_text('library Blocks { export Cell from "Cell.xdl" }\n')
        self.left.write_text('library Blocks { export Cell from "right.xdl" }\n')
        self.source = ('import vendor.first // Cell 😀\r\n as A\r\nimport other.first as B\r\n'
                       'module Top(in Cell:bit, out q:bit){\r\n'
                       '\tinst u = A // A.Cell\r\n\t . Cell(d=Cell)\r\n'
                       ' inst v = B.Cell(d=u.q)\r\n drive q = v.q\r\n}\r\n')
        self.top.write_bytes(self.source.encode())
        self.manifest = self.root / "xdl.toml"
        self.manifest.write_text('version=1\ntop="Top"\nsource="Top.xdl"\n[libraries]\n'
                                 '"vendor.first"="lib.xdl"\n"other.first"="left.xdl"\n')

    @staticmethod
    def at(path, row, column):
        return {"textDocument": {"uri": path.as_uri()},
                "position": {"line": row, "character": column}}

    @staticmethod
    def loc(path, line, start, end):
        return {"uri": path.as_uri(), "range": span(line, start, end)}

    def clean(self, *files):
        for path, version in sorted(files):
            self.assertEqual(self.diagnostics(path.as_uri(), version), [])

    def refs(self, position, include=True):
        return self.request("textDocument/references", **position, context={"includeDeclaration": include})


class Navigation(Session):
    def test_cross_file_and_local_identity_in_overlays(self):
        self.start("--project", self.manifest)
        self.open(self.top.as_uri(), self.source)
        self.clean((self.top, 1))
        leaf = self.loc(self.leaf, 0, 7, 11)
        other = self.loc(self.right, 0, 7, 11)
        for row, col, target in ((5, 6, leaf), (6, 13, other), (4, 10, self.loc(self.top, 1, 4, 5)),
                                 (3, 16, None), (5, 11, None), (4, 16, None), (0, 10, None)):
            self.assertEqual(self.request("textDocument/definition", **self.at(self.top, row, col)), target)
        self.assertCountEqual(self.refs(self.at(self.top, 5, 4)),
                              [leaf, self.loc(self.index, 0, 24, 28), self.loc(self.top, 5, 4, 8)])
        self.assertEqual(self.refs(self.at(self.top, 4, 10), False), [self.loc(self.top, 4, 10, 11)])
        self.open(self.leaf.as_uri(), "// 😀\n"+self.body)
        self.clean((self.top, 1), (self.leaf, 1))
        self.assertEqual(self.request("textDocument/definition", **self.at(self.top, 5, 4)),
                         self.loc(self.leaf, 1, 7, 11))
        self.shutdown()

    def test_moved_project_two_packages_and_private_helper(self):
        folder = self.root / "moved"
        shutil.copytree("experiments/logical_project/workspace", folder)
        low = folder / "low/Lower.xdl"
        high = folder / "high/Upper.xdl"
        index = folder / "lib/math.xdl"
        mod = folder / "lib/Sum.xdl"
        self.start("--project", folder / "xdl.toml")
        self.open(low.as_uri(), low.read_text())
        self.clean((low, 1))
        self.open(mod.as_uri(), mod.read_text())
        self.clean((low, 1), (mod, 1))
        self.assertCountEqual(self.refs(self.at(low, 3, 20), False),
                              [self.loc(low, 3, 19, 22), self.loc(high, 3, 19, 22), self.loc(index, 1, 11, 14)])
        self.assertEqual(self.request("textDocument/definition", **self.at(mod, 1, 16)),
                         self.loc(folder / "lib/Leaf.xdl", 2, 7, 11))
        self.shutdown()
