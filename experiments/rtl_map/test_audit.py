"""Reject stale source spans, including wires without literal Xumi names."""
import unittest

from .audit import signal_source, token


class SourceSpans(unittest.TestCase):
    def test_expanded_declarations_and_call_sites(self):
        src = [b"let lane[i] = sar(value, shift)"]
        site = dict(line=1, column=5, end_column=9)
        op = dict(line=1, column=15, end_column=18)
        for name, at in (("lane$gen$0$2", site), ("xumi$fn$lane$3$$result", site),
                         ("xumi$fn$apply$4$lane", site), ("xumi$repeat$10", op)):
            with self.subTest(name=name):
                obj = dict(at=at, role="wire", bind=0)
                signal_source(src, name, obj, [])
                obj["at"] = op if at == site else site
                with self.assertRaises(ValueError):
                    signal_source(src, name, obj, [])
        for name in ("lane$gen$1$invalid", "xumi$unknown$0"):
            with self.assertRaises(ValueError):
                signal_source(src, name, dict(at=site, role="wire", bind=0), [])

    def test_array_driver_and_source_bounds(self):
        src = [b"data[index]"]
        site = dict(line=1, column=6, end_column=11)
        obj = dict(at=site, role="wire", bind=0)
        signal_source(src, "xumi$array$12", obj, [dict(at=site)])
        with self.assertRaises(ValueError):
            signal_source(src, "xumi$array$12", obj, [dict(at=dict(line=1, column=1, end_column=5))])
        for invalid in (dict(line=0), dict(line=2), dict(column=0), dict(end_column=13)):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "invalid location"):
                token(src, site | invalid)
