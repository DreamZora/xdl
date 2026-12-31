"""Negative controls for the engine failure and retry matrix."""

import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import engine_errors as errors


class FirstErrorTest(unittest.TestCase):
    def test_earliest_failure_on_both_front_ends(self):
        rows = [dict(inputs={"rst": 1}, expect={"q": 0}),
                dict(inputs={"rst": 0}, before={"q": 0}, expect={"q": 1})]
        at = errors.span("top.xum", 8, 11, "count")
        raw, prefix, expected, detail = errors.fault(rows, errors.observations(rows), 2,
                                                     "q", at, "Counter", {})
        self.assertTrue(raw.endswith(b'{\n'))
        self.assertEqual(expected["event"]["phase"], "before")
        self.assertEqual(expected["secondary"]["line"], 2)
        message = detail + "{}"
        diag = expected | dict(message=message)
        reply = dict(version=1, ok=False, trace=[json.loads(prefix)], diagnostic=diag)
        err = f"top.xum:8:11: E_MISMATCH: {message} (end column 16)\n".encode()
        cli = CompletedProcess([], 1, prefix, err)
        errors.check_failure(reply, cli, expected, prefix, detail)
        for mutation in (dict(trace=[]), dict(trace=reply["trace"]*2),
                         dict(diagnostic=diag | {"secondary": at}),
                         dict(diagnostic=diag | {"event": expected["event"] | {"actual": False}}),
                         dict(diagnostic=diag | {"event": expected["event"] | {"phase": "after"}})):
            with self.assertRaises(ValueError):
                errors.check_failure(reply | mutation, cli, expected, prefix, detail)
        for out, stderr in ((prefix * 2, err), (b"", err), (prefix, err * 2),
                            (prefix, err.replace(b":8:", b":7:"))):
            with self.assertRaises(ValueError):
                result = CompletedProcess([], 1, out, stderr)
                errors.check_failure(reply, result, expected, prefix, detail)

    def test_engine_failure_cannot_hide_behind_an_interpreter_success(self):
        primary = errors.span("top.xum", 1, 8, "Counter")
        diag = dict(code="E_TARGET", event=None, instance="Counter", params={},
                    primary=primary, secondary=None)
        for name in ("ORC", "interpreter"):
            message = errors.EDGE.replace("ORC", name)
            reply = dict(version=1, ok=False, trace=[], diagnostic=diag | dict(message=message))
            err = f"top.xum:1:8: E_TARGET: {message} (end column 15)\n".encode()
            result = CompletedProcess([], 1, b"", err)
            if name == "ORC":
                errors.check_failure(reply, result, diag, b"", errors.EDGE)
            else:
                with self.assertRaises(ValueError):
                    errors.check_failure(reply, result, diag, b"", errors.EDGE)

        run = errors.Run(Path("xumi"), None, Path("."), ["top.xum"], {})
        for engine, reused in (("interpreter", True), ("orc", False)):
            end = json.loads(errors.complete([], engine, "sim"))
            reply = dict(version=1, ok=True, trace=[end], rebuilt=[], plan_reused=reused)
            with patch.object(run, "invoke", return_value=(reply, None)), self.assertRaises(ValueError):
                run.success("orc", "sim", [], [], True, cli=False)

    def test_archive_requires_distinct_binaries_and_all_retries(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "errors.json"
            tools = dict(compiler="a"*64, standalone="b"*64)
            matrix = errors.report(tools)
            path.write_text(json.dumps(matrix))
            self.assertEqual(len(errors.validate(path)["faults"]), 10)
            path.write_text(json.dumps(matrix | {"compiler": tools["standalone"]}))
            with self.assertRaises(ValueError):
                errors.validate(path)
            matrix["rejected"]["child"]["fallback"]["explicit"] = False
            path.write_text(json.dumps(matrix))
            with self.assertRaises(ValueError):
                errors.validate(path)
