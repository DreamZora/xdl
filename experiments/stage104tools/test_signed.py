"""Exercise optional tool entry points using the compiler's v1/v2 artifacts."""
from argparse import Namespace
import json
from itertools import product
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.assist.events import EventGraph
from xumi_tools.bind.build import read_project
from xumi_tools.bind.contract import contract
from xumi_tools.catalog import select
from xumi_tools.contracts.replay import snapshot
from xumi_tools.editor.navigation import Index, Site
from xumi_tools.editor.rename import rename
from xumi_tools.editor.server import Server
from xumi_tools.editor.syntax import format_text
from xumi_tools.editor.text import Document, apply_changes
from xumi_tools.extensions import resolve as extensions
from xumi_tools.mapping import operations
from xumi_tools.project import ProjectError, build, check_boundaries, resolve
from xumi_tools.records import Catalog
from xumi_tools.trace import Graph
from xumi_tools.verify.formal import interface


XUMI = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
CASES = Path("experiments/stage95/signed")


class TypedTools(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_leaf_and_legacy(self):
        for folder, version in (("plain", 1), ("typed", 2)):
            with self.subTest(folder=folder):
                command = [str(XUMI), str(CASES / folder / "multiply.xum")]
                signature, _ = snapshot(command, [])
                self.assertEqual(signature["format"], f"xumi-signature-v{version}")
                self.assertEqual(interface(command).outputs, {"result": 5})
                ir, mapping = (json.loads(subprocess.check_output([*command, "--emit", kind]))
                               for kind in ("ir", "map"))
                self.assertEqual(ir["format"], f"xumi-ir-v{version}")
                spec = dict(inputs=dict(a=3, gain=2), outputs=dict(result=5),
                            latency=0, state_bits=0, behavior=dict(
                                kind="combinational", dependencies=dict(result=["a", "gain"])))
                pins = contract(ir, mapping["definitions"]["multiply"], spec)
                self.assertEqual(set(pins), {"a", "gain", "result"})

    def test_mixed_project(self):
        top, lib, manifest = (self.root/s for s in ("measure.xum", "cells.xum", "xumi.toml"))
        signed = self.root / "product.xum"
        signed.write_text("module product(in a:sint[3], in b:sint[2], out y:sint[5]) {\n"
                          "    drive y = smul(a, b)\n}\n")
        (self.root / "high_bit.xum").write_text(
            "module high_bit(in x:uint[5], out flag:bit) { drive flag=bit_at(x, 4) }\n")
        lib.write_text('library cells {\n    export product from "product.xum"\n'
                       '    export high_bit from "high_bit.xum"\n}\n')
        top.write_text("import local.cells\nmodule measure(in a:sint[3], in b:sint[2], out q:bit) {\n"
                       "    inst p = cells.product(a=a, b=b)\n"
                       "    inst h = cells.high_bit(x=as_uint(p.y))\n"
                       "    drive q=h.flag\n}\n")
        manifest.write_text('version = 1\ntop = "measure"\nsource = "measure.xum"\n'
                            '[libraries]\n"local.cells" = "cells.xum"\n')
        with select(XUMI, {"local.cells": lib}, []) as library:
            pin = library.signature("local.cells.product")["signature"]["outputs"]["y"]
            self.assertEqual(pin["type"], "sint[5]")
            self.assertEqual(library.signature("local.cells.high_bit")["signature"]["format"],
                             "xumi-signature-v1")

        caller = self.root / "caller.xum"
        caller.write_text("module caller(in a:sint[3], in b:sint[2], out q:sint[5]) {\n"
                          "    inst p = product(a=a, b=b)\n    drive q = p.y\n}\n")
        command = Namespace(compiler=XUMI, top=caller, lib=[signed], param=[])
        exported, _, _, _ = read_project(command, extensions([], base=self.root))
        self.assertEqual(exported["format"], "xumi-project-v2")

        built = build(manifest, XUMI, write_lock=True)
        ir = built.artifacts["ir"]
        self.assertEqual(ir["format"], "xumi-project-v2")
        versions = {unit["format"] for unit in ir["definitions"].values()}
        self.assertEqual(versions, {"xumi-ir-v1", "xumi-ir-v2"})
        _, rows = operations(ir, {"product": dict(modes=["smul"], shapes=[[3, 2]])})
        use, = rows["product"]
        self.assertEqual((use["instance"], use["at"]["line"]), ("measure.p", 2))
        data = Graph(ir).trace("q", 1, bit=0)
        events = EventGraph(ir, [dict(inputs=dict(a=7, b=1))]).trace("q", 1, bit=0)
        for trace in data, events:
            paths = {node["path"]: node for node in trace["rows"]}
            self.assertIn("measure.a", paths)
            self.assertIn("measure.h.x", paths)
            origin = paths["measure.p.y"]["driver"]
            self.assertEqual((Path(origin["file"]).name, origin["line"]), ("product.xum", 2))

        report = json.loads(subprocess.check_output(
            [sys.executable, "-m", "xumi_tools", "resources", manifest, "--compiler", XUMI]))
        self.assertEqual(set(report["paths"]), {"measure", "measure.p", "measure.h"})
        project = resolve(manifest, compiler=XUMI)
        server = Server(XUMI, project=project, compiler_session="persistent")
        self.addCleanup(server.session.close)
        docs = {top: Document(top.as_uri(), 1, top.read_text())}
        index = Index(server, top, docs)
        self.assertEqual(index.targets[Site(top, 2, 19, "product")], Site(signed, 0, 7, "product"))
        members = index.workspace.groups()[top]
        self.assertIsNone(index.workspace.check(server.session, top, members, require_module=signed))
        leaf = ir["definitions"][ir["definitions"]["measure"]["instances"]["p"]["definition"]]
        leaf["source"] = "undeclared.xum"
        with self.assertRaisesRegex(ProjectError, "unknown source"):
            check_boundaries(project, ir)
        leaf["format"] = "xumi-ir-v3"
        with self.assertRaisesRegex(ValueError, "unsupported IR format"):
            Graph(ir)

    def test_contextual_name_and_literal(self):
        path = self.root / "mixed.xum"
        text = ("module mixed(in x:sint[3], out q:sint[3]){\n"
                "    struct sint { delta: sint[3] }\n"
                "    let r: sint = sint(delta=x)\n"
                "    drive q=r.delta < -1 ? -1 : r.delta\n"
                "}\n")
        path.write_text(text)
        server = Server(XUMI)
        self.addCleanup(server.session.close)
        server.versioned = True
        server.docs[path] = Document(path.as_uri(), 1, text)
        params = dict(textDocument=dict(uri=path.as_uri()), position=dict(line=1, character=11))
        rename(server, "textDocument/prepareRename", path, params, 8192)
        edit = rename(server, "textDocument/rename", path, dict(params, newName="offset"), 8192)
        edits = edit["documentChanges"][0]["edits"]
        changed = apply_changes(text, [dict(range=e["range"], text=e["newText"]) for e in edits])
        self.assertEqual(changed, text.replace("sint ", "offset ").replace("sint(", "offset("))
        self.assertIn("r.delta < -1 ? -1 : r.delta", format_text(changed))
        self.assertEqual(format_text("const K=W-1"), "const K = W - 1")

    def test_signed_records(self):
        spec, codec = self.root / "layout.json", self.root / "codec.xum"
        for w, flag in ((1, False), (3, False), (3, True)):
            width = w + int(flag)
            fields = [["delta", 0, f"sint[{w}]"]]
            if flag:
                fields.append(["flag", w, "bit"])
            spec.write_text(json.dumps(dict(records=dict(pair=dict(width=width, fields=fields)))))
            codec.write_text(Catalog(spec).codec("pair"))
            signature = json.loads(subprocess.check_output([XUMI, codec, "--emit", "signature"]))
            self.assertEqual(signature["outputs"]["read_delta"]["type"], f"sint[{w}]")
            self.assertEqual(signature["outputs"]["packed_word"]["type"], f"uint[{width}]")
            mask = (1 << w) - 1
            rows = []
            for value, raw in product(range(1 << width), repeat=2):
                pins = dict(value_delta=value & mask, raw_word=raw)
                expect = dict(packed_word=value, mask_delta=mask, read_delta=raw & mask)
                if flag:
                    pins.update(value_flag=value >> w)
                    expect.update(mask_flag=1 << w, read_flag=raw >> w)
                rows.append(json.dumps(dict(inputs=pins, expect=expect)))
            reply = subprocess.check_output([XUMI, codec, "--sim", "-"],
                                            text=True, input="\n".join(rows) + "\n")
            self.assertEqual(json.loads(reply.splitlines()[-1])["checked"], len(rows))
