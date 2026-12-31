"""Test the shared argument contract without synthesis or a device library."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

from xumi_tools.mapping import __main__ as cli


class Mapping(TestCase):
    def invoke(self, *opts, **kwargs):
        argv = ["map", "Unit.xum", "--out", "unused", "--check", *opts]
        with (patch.object(sys, "argv", argv), patch.object(cli, "build", return_value={}) as build,
              patch.object(cli, "compare") as compare, redirect_stdout(StringIO())):
            self.assertEqual(cli.main(**kwargs), 0)
            compare.assert_called_once()
            args, _ = build.call_args.args
            return args.target, args.require or [], args.logic

    def test_legacy_and_pinned_arguments(self):
        for op in ("ram", "product"):
            pin = dict(target=Path("fixed.toml"), required=op)
            self.assertEqual(self.invoke(**pin),
                             self.invoke("--target", "fixed.toml", "--require", op))
            self.assertEqual(self.invoke("--logic", **pin),
                             self.invoke("--target", "fixed.toml", "--logic"))

    def test_cannot_change_profile_or_requirement(self):
        for args in (["--target", "other"], ["--t=other"], ["--require", "product"],
                     ["--re=ram"], ["--logic", "--r=ram"]):
            with self.subTest(args=args), redirect_stderr(StringIO()) as errors:
                with self.assertRaises(SystemExit) as exc:
                    self.invoke(*args, target=Path("fixed.toml"), required="product")
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("E_PROFILE", errors.getvalue())

    def test_adapter_needs_both_settings(self):
        for opts in (dict(target=Path("fixed.toml")), dict(required="product")):
            with self.subTest(opts=opts), redirect_stderr(StringIO()) as errors:
                with self.assertRaises(SystemExit):
                    self.invoke(**opts)
                self.assertIn("E_PROFILE", errors.getvalue())
