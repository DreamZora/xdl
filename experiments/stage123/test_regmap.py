"""Definition diagnostics and output ownership for the optional regmap command."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import sys
import unittest

from xumi_tools.regmap import load
from xumi_tools.regmap.__main__ import generate

PANEL = Path(__file__).with_name("panel.toml")


class TestRegisterMap(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "table.toml"
        self.dest = self.path.parent / "reg build"

    def test_invalid_description_is_rejected_before_output(self):
        source = PANEL.read_text()
        cases = [
            ('module = "panel"', 'module = "sync"', "reserved Xumi name"),
            ('name = "gain"', 'name = "x..y"', "identifier"),
            ('name = "gain"', 'name = "pending"', "already used by register[0]"),
            ("0x04", "0x00", "overlaps register[0]"),
            ("0x04", "0x01", "not word aligned"),
            ("0x04", "-4", "register[1].offset"),
            ("0x04", "0x100000000", "register[1].offset"),
            ('access = "rw"', 'access = "write"', "register[0].access"),
            ('access = "rw"', 'access = "ro"', "live input"),
            ("width = 12", "widht = 12", "widht"),
            ("width = 12", "width = 33", "register[0].width"),
            ("width = 12", "width = true", "register[0].width"),
            ("width = 12", "width = 0", "register[0].width"),
            ("0x123", "0x1000", "register[0].reset"),
        ]
        for old, new, msg in cases:
            with self.subTest(new=new):
                self.path.write_text(source.replace(old, new, 1))
                with self.assertRaises(ValueError) as exc:
                    generate(self.path, self.dest)
                self.assertIn(msg, str(exc.exception))
                self.assertFalse(self.dest.exists())

    def test_read_clear_and_write_one_are_distinct_software_operations(self):
        generate(PANEL, self.dest)
        c = (self.dest / "panel.h").read_text()
        rust = (self.dest / "panel.rs").read_text()
        for text in (c, rust):
            self.assertIn("clear_pending", text)
            self.assertIn("take_errors", text)
            for method in ("write_pending", "write_version", "read_errors", "write_errors"):
                self.assertNotIn(method, text)
        rows = load(PANEL).registers
        guide = (self.dest / "panel.md").read_text()
        for row in rows:
            self.assertIn(f"| 0x{row.offset:08x} | {row.name} | {row.width} | "
                          f"{row.access.upper()} | 0x{row.mask:08x} |", guide)

    def test_cli_preserves_earlier_output(self):
        self.dest.mkdir()
        command = [sys.executable, "-m", "xumi_tools", "regmap", PANEL, "--out", self.dest]
        subprocess.run(command, check=True)
        files = {p.name: p.read_bytes() for p in self.dest.iterdir()}
        self.assertEqual(set(files), {"panel." + ext for ext in ("xum", "jsonl", "h", "rs", "md")})
        failed = subprocess.run(command, text=True, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("E_REGMAP", failed.stderr)
        self.assertEqual(files, {p.name: p.read_bytes() for p in self.dest.iterdir()})

    def test_stalled_command_remains_stable(self):
        generate(PANEL, self.dest)
        rows = (self.dest / "panel.jsonl").read_text().splitlines()
        inputs = [json.loads(row)["inputs"] for row in rows]
        stalled = 0
        for old, new in zip(inputs, inputs[1:]):
            if old["req"] and not old["ready"]:
                stalled += 1
                for pin in ("req", "wr", "addr", "wdata", "wstrb"):
                    self.assertEqual(old[pin], new[pin], pin)
        self.assertEqual(stalled, 2)
