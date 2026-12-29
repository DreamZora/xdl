import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.editor.syntax import format_text, symbols
from . import COMPILER, EDITOR

BEFORE = "module M(in x:bit,out y:bit){\ndrive y=x\n}"
AFTER = "module M(in x: bit, out y: bit) {\n    drive y = x\n}"


class Layout(unittest.TestCase):
    def test_cli(self):
        def invoke(text, *args):
            return subprocess.run([*EDITOR, "fmt", *args], input=text.encode(), capture_output=True,
                                  timeout=8)
        self.assertEqual(invoke(BEFORE).stdout, AFTER.encode())
        self.assertEqual(invoke(BEFORE, "--check").returncode, 1)
        self.assertEqual(invoke(AFTER, "--check").returncode, 0)
        for text in ("{]", "(", "\r", "(! =)", "\x1f"):
            result = invoke(text)
            self.assertEqual((result.returncode, result.stdout), (2, b""))
            self.assertNotIn(b"Traceback", result.stderr)

    def test_comments_tokens_and_crlf(self):
        source = ("module   M[W:pos=2](\r\nin clk:clock @period(1.2ns),out q:uint[W]\r\n){\r\n"
                  "// 😀 } [   \r\nlet n=x.y+&z\r\ndrive q=!p?x+%1:(p?y-%1:z)// 😀 } [\r\n}\r\n")
        expected = ("module M[W: pos = 2](\r\n    in clk: clock @period(1.2ns), out q: uint[W]\r\n) {\r\n"
                    "    // 😀 } [   \r\n    let n = x.y +& z\r\n"
                    "    drive q = !p ? x +% 1 : (p ? y -% 1 : z) // 😀 } [\r\n}\r\n")
        self.assertEqual(format_text(source), expected)
        self.assertEqual(format_text(expected), expected)

    def test_constant_calls_are_one_token(self):
        raw = ("const W=$bits($ceil_div(N,8)-1)\r\n"
               "const H=N/(2*$floor_div(N,4))// $bits stays here\r\n")
        expected = ("const W = $bits($ceil_div(N, 8) - 1)\r\n"
                    "const H = N / (2 * $floor_div(N, 4)) // $bits stays here\r\n")
        self.assertEqual(format_text(raw), expected)
        self.assertEqual(format_text(expected), expected)
        # Keep invalid names intact for diagnostics. Don't repair a separated sigil.
        self.assertEqual(format_text("let x=$ bits(1)"), "let x = $ bits(1)")
        self.assertEqual(format_text("let x=$1bits(1)"), "let x = $1bits(1)")

    def test_examples(self):
        paths = sorted(p for p in Path("examples").rglob("*.xdl")
                       if p.name not in {"step.xdl", "clocked.xdl"})
        self.assertGreaterEqual(len(paths), 144)
        for path in paths:
            with self.subTest(path=path):
                text = format_text(path.read_bytes().decode())
                self.assertEqual(format_text(text), text)

    def test_symbol_scopes(self):
        text = Path("examples/clocks/level.xdl").read_text()
        result = symbols("file:///level.xdl", text)
        scopes = {s["name"]: s.get("containerName") for s in result}
        self.assertEqual((scopes["held"], scopes["sampled"]), ("LevelBridge.src", "LevelBridge.dst"))
        text = "module R(in rom: bit, out q: bit){ let a = rom drive q = a } // let hidden"
        self.assertEqual([s["name"] for s in symbols("file:///r.xdl", text)], ["R", "rom", "q", "a"])


def strip_columns(obj):
    if isinstance(obj, dict):
        if obj.keys() == {"line", "column", "end_column"}:
            return {"line": obj["line"]}
        return {key: strip_columns(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [strip_columns(value) for value in obj]
    return obj


class Compile(unittest.TestCase):
    def test_behavior(self):
        cases = [
            (["blink/next"], ["-P", "CLK_HZ=18", "-P", "BLINK_HZ=3"], "sim", "blink/short", 5),
            (["uart/UartTx", "fifo2/next"], [], "sim", "uart/short", 33),
            (["clocks/level"], [], "events", "clocks/level", 59),
            (["hierarchy/Pair", "hierarchy/Lane", "counter/next"], [], None, None, 0),
        ]
        for sources, params, mode, test, count in cases:
            with self.subTest(top=sources[0]), TemporaryDirectory() as tmp:
                files = [Path(tmp) / f"{i}.xdl" for i in range(len(sources))]
                args = [COMPILER, files[0], *params]
                for path, source in zip(files, sources):
                    text = Path(f"examples/{source}.xdl").read_text()
                    path.write_text("\n".join(re.sub(r" +", "  ", line.lstrip())
                                              for line in text.split("\n")))
                    if path != files[0]:
                        args.extend(["--lib", path])
                vectors = Path(f"examples/{test}.jsonl") if mode else None

                def compile_all():
                    def run(*flags):
                        return subprocess.check_output([*args, *flags], timeout=10)
                    ir = json.loads(run("--emit", "ir"))
                    rtl = [run("--emit", lang, "--no-source-comments") for lang in ("sv", "v")]
                    if mode:
                        rows = [json.loads(line) for line in run("--" + mode, vectors).splitlines()]
                        expected = [json.loads(line) for line in vectors.read_text().splitlines()]
                        self.assertEqual(len(expected), count)
                        self.assertEqual(len(rows), count + 1)
                        self.assertEqual(rows[-1]["checked"], count)
                        for actual, want in zip(rows, expected):
                            self.assertEqual(actual["after"], want["expect"])
                            self.assertEqual(actual.get("before"), want.get("before"))
                    return ir, rtl

                baseline, original_rtl = compile_all()
                for path in files:
                    source = path.read_text()
                    formatted = format_text(source)
                    self.assertNotEqual(formatted, source)
                    self.assertEqual(format_text(formatted), formatted)
                    path.write_text(formatted)
                candidate, formatted_rtl = compile_all()
                self.assertNotEqual(candidate, baseline)
                self.assertEqual(strip_columns(candidate), strip_columns(baseline))
                self.assertEqual(original_rtl, formatted_rtl)

                if test == "blink/short":
                    path = files[0]
                    path.write_text(path.read_text().replace("!lit", "lit"))
                    changed = json.loads(subprocess.check_output([*args, "--emit", "ir"], timeout=10))
                    self.assertNotEqual(strip_columns(changed), strip_columns(baseline))
                    bad = subprocess.run([*args, "--sim", vectors], capture_output=True, timeout=10)
                    self.assertNotEqual(bad.returncode, 0)
                    self.assertIn(b"sample 4", bad.stderr)
