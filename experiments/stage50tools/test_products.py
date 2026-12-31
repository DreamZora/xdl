"""Exercise two consumers on the actual 3-by-5 product IR, including bit direction."""
import json
import os
import subprocess
from pathlib import Path
import unittest

from xumi_tools.ranges import check
from xumi_tools.trace import Graph


class Products(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        archived = json.loads(Path(__file__).with_name("products.json").read_bytes())
        source = "experiments/stage50hw/Products.xum"
        cls.ir = json.loads(subprocess.check_output([
            os.getenv("XUMI_COMPILER", "target/release/xumi"), source,
            "-P", "A=3", "-P", "B=5", "--emit", "ir",
        ]))
        if archived["format"] != "xdl-ir-v1" or cls.ir != dict(archived, format="xumi-ir-v1", source=source):
            raise ValueError("product IR differs from the archived hardware")

    def test_signedness_belongs_to_the_operation(self):
        for signed, u, s in [(False, [0, 217], [0, 255]), (True, [-126, 126], [-60, 64])]:
            for signal, bound in [("unsigned_full", u), ("signed_full", s)]:
                report = check(self.ir, signal, signed=signed)
                self.assertEqual(report["bound"], bound)
        # 0b111 times 0b11111 represents -1 times -1 in smul.
        for signal, value in [("unsigned_full", 217), ("signed_full", 1)]:
            result = check(self.ir, signal, assume={"a": [7, 7], "b": [31, 31]})
            self.assertEqual(result["bound"], [value, value])

    def test_product_bit_dependencies(self):
        graph = Graph(self.ir)
        for name in ("unsigned_full", "signed_full"):
            for i in range(8):
                rows = graph.trace(name, 1, bit=i)["rows"]
                masks = {row["path"]: int(row["bits"], 16) for row in rows}
                for pin, width in [("Products.a", 3), ("Products.b", 5)]:
                    self.assertEqual(masks[pin], (1 << min(i+1, width))-1)
        rows = graph.trace("b", 1, bit=3, direction="downstream")["rows"]
        masks = {row["path"]: int(row["bits"], 16) for row in rows}
        self.assertEqual(masks["Products.unsigned_full"], 0xf8)
        self.assertEqual(masks["Products.signed_full"], 0xf8)
