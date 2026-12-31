"""Validation, policy behavior, stable pointers, and refusal of stale products."""

import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.enums import EnumError, generate, verify

HERE = Path(__file__).parent


def raw(name="AudioMode"):
    return (HERE / (name + ".json")).read_bytes()


def encode(spec):
    return json.dumps(spec).encode()


class EnumTest(unittest.TestCase):
    def refusal(self, code, at, *args):
        with self.assertRaises(EnumError) as raised:
            (generate if len(args) == 1 else verify)(*args)
        self.assertEqual((raised.exception.code, raised.exception.pointer), (code, at))

    def test_declarations(self):
        base = json.loads(raw())
        for code, at, edits in [
            ("E_SHAPE", "", {"other": 0}),
            ("E_NAME", "/module", {"module": "module"}),
            ("E_NAME", "/members", {"members": {"Quiet\n": 0}}),
            ("E_RANGE", "/version", {"version": True}),
            ("E_RANGE", "/width", {"width": 0}),
            ("E_RANGE", "/result_width", {"result_width": 65}),
            ("E_SHAPE", "/members", {"members": {}}),
            ("E_SHAPE", "/members", {"members": {f"Ab{i}": i for i in range(65)}}),
            ("E_ENCODING", "/members/Pass", {"members": {"Quiet": 0, "Pass": 0}}),
            ("E_RANGE", "/members/Quiet", {"members": {"Quiet": 4}}),
            ("E_RANGE", "/members/Quiet", {"members": {"Quiet": False}}),
            ("E_RANGE", "/members/Quiet", {"members": {"Quiet": -1}}),
            ("E_SHAPE", "/invalid", {"invalid": {"value": 0, "as": "Pass"}}),
            ("E_MEMBER", "/invalid/as", {"invalid": {"as": "Mute"}}),
            ("E_SHAPE", "/invalid", {"invalid": {}}),
            ("E_RANGE", "/invalid/value", {"invalid": {"value": 4}}),
            ("E_MISSING", "/arms", {"arms": base["arms"][:2]}),
            ("E_OVERLAP", "/arms/3/when/0", {"arms": base["arms"] + base["arms"][:1]}),
            ("E_OVERLAP", "/arms/0/when/1", {"arms": [dict(when=["Pass", "Pass"], value=0)]}),
            ("E_SHAPE", "/arms/0/when", {"arms": [dict(when=[], value=0)]}),
            ("E_SHAPE", "/arms/0", {"arms": [dict(when=["Pass"], value=0, mask=0)]}),
            ("E_RANGE", "/arms/0/value", {"arms": [dict(when=["Pass"], value=0.5)]}),
            ("E_MEMBER", "/arms/0/when/0", {"arms": [dict(when=["Mute"], value=0)]}),
        ]:
            with self.subTest(edit=edits):
                self.refusal(code, at, encode(base | edits))
        del base["invalid"]
        self.refusal("E_SHAPE", "", encode(base))
        self.refusal("E_DUP", "", raw().replace(b'"Quiet": 0', b'"Quiet": 0, "Quiet": 1'))
        self.refusal("E_JSON", "", b"\xff")
        self.refusal("E_SIZE", "", b" " * 65537)

    def test_source_trace(self):
        spec = raw("QueueOp")
        source, trace = generate(spec)
        verify(spec, source, trace)
        lines = source.decode().splitlines()
        origins = json.loads(trace)["lines"]
        self.assertEqual(list(origins), [str(i+1) for i in range(len(lines))])
        self.assertEqual(origins[str(len(lines)-1)], ["/invalid/as", "/arms/0/value"])
        self.assertEqual(origins[str(lines.index("    let hit_Pop = code == 2")+1)], ["/members/Pop"])
        self.assertIn(["/arms/0", "/members/Peek", "/members/Hold"], origins.values())
        changed = json.loads(spec)
        changed["arms"][0]["value"] = 2
        self.assertIn(b"\n        2\n}", generate(encode(changed))[0])
        self.refusal("E_STALE_MAP", "", spec + b"\n", source, trace)
        self.refusal("E_STALE_MAP", "", spec, source, trace.replace(b"/members/Pop", b"/members/Push"))
        self.refusal("E_STALE_SOURCE", "", spec, source.replace(b"== 2", b"== 0"), trace)

    def test_compact_trace(self):
        spec = raw("QueueOp")
        source, trace = generate(spec, compact=True)
        verify(spec, source, trace, compact=True)
        self.refusal("E_STALE_SOURCE", "", spec, source, trace)
        self.assertNotIn(b"hit_Hold", source)
        self.assertIn(["/invalid/as", "/arms/0/value", "/arms/0", "/members/Peek", "/members/Hold"],
                      json.loads(trace)["lines"].values())
        # A large sparse code must never enumerate its entire domain.
        wide = json.loads(spec)
        wide["width"] = 64
        wide["members"]["Peek"] = 2**64-1
        sparse, _ = generate(encode(wide), compact=True)
        self.assertIn(b"code == 18446744073709551615", sparse)
        self.assertIn(b"drive invalid = !(", sparse)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            decl, xumi, trace = [Path(tmp)/name for name in ("test.json", "AudioMode.xum", "map.json")]
            decl.write_bytes(raw())
            cmd = [sys.executable, "-m", "xumi_tools.enums", decl]
            xumi.write_bytes(run(cmd, capture_output=True, check=True).stdout)
            trace.write_bytes(run([*cmd, "--map"], capture_output=True, check=True).stdout)
            run([*cmd, "--check", xumi, trace], capture_output=True, check=True)
            mismatch = run([*cmd, "--compact", "--check", xumi, trace], capture_output=True)
            self.assertEqual(mismatch.returncode, 1)
            self.assertIn(b"E_STALE_SOURCE", mismatch.stderr)
            decl.write_bytes(raw() + b"\n")
            result = run([*cmd, "--check", xumi, trace], capture_output=True)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(b"E_STALE_MAP", result.stderr)
            decl.write_bytes(raw().replace(b'"Reverse": 2', b'"Reverse": 0'))
            result = run(cmd, capture_output=True)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertIn(b"E_ENCODING #/members/Reverse", result.stderr)
