"""Recheck coverage and independently audit the rounding and queue oracles."""
import json
import unittest
from fractions import Fraction

from . import HERE, POINTS, WIDE, expected, mutate, pins, rows


class OracleTests(unittest.TestCase):
    def test_signed_quotients_and_selected_bits(self):
        for w, f, _ in (*POINTS, WIDE):
            for sample in rows(w, f, 1):
                ins = sample['inputs']
                x = ins['data_in']
                signed = x if x < 1 << (w - 1) else x - (1 << w)
                real = Fraction(signed, 1 << f)
                width = w - f + 1
                rounded = round(real) & ((1 << width) - 1)
                merged = sum((1 << i) & (rounded if ins['mask'] >> i & 1 else ins['prior'])
                             for i in range(width))
                self.assertEqual(pins(x, ins['prior'], ins['mask'], w, f),
                                 dict(rounded=rounded, inexact=int(real.denominator != 1),
                                      merged=merged, changed=int(merged != ins['prior'])))

    def test_enable_reset_and_bubbles(self):
        for point in (*POINTS, WIDE):
            sequence = list(rows(*point))
            sent = []
            lost = held = delivered = bubbles = 0
            for row in sequence:
                ins = row['inputs']
                if ins['rst']:
                    lost += any(word is not None for word in sent[-point[2]:])
                    sent.clear()
                elif ins['advance']:
                    sent.append(row['expect']['merged'] if ins['valid_in'] else None)
                elif row['before']['valid_out']:
                    held += 1
                word = sent[-point[2]] if len(sent) >= point[2] else None
                self.assertEqual(row['expect']['valid_out'], int(word is not None))
                self.assertEqual(row['expect']['data_out'], word or 0)
                if ins['advance'] and len(sent) >= point[2]:
                    delivered += word is not None
                    bubbles += word is None
            self.assertTrue(min(lost, held, delivered, bubbles) > 0)
            self.assertIsNone(expected(sequence, 'interpreter')[0]['before'])
        src = (HERE / 'Blend.xdl').read_text()
        self.assertNotEqual(mutate(src), src)


class AuditTests(unittest.TestCase):
    def test_keys_across_compiler_rebuilds(self):
        from .__main__ import behavior

        def report(key):
            return {'migration': {'before': {'key': 'old'}, 'after': {'key': key, 'lock': 'pin'}}}

        self.assertNotEqual(behavior(report('new'), False), behavior(report('other'), False))
        self.assertEqual(behavior(report('new'), True), behavior(report('other'), True))
        self.assertEqual(behavior(report('new'), True)['migration']['after'], {'lock': 'pin'})
        with self.assertRaises(ValueError):
            behavior(report('old'), True)

    def test_samples(self):
        from .measure import LABELS, PHASES, summary

        archived = json.loads((HERE / 'results.json').read_text())
        for name in ('pilot', 'latency', 'repeat'):
            report = json.loads((HERE / f'{name}.json').read_text())
            labels = set(LABELS[:-1] if name == 'pilot' else LABELS)
            self.assertEqual(report['compiler'], archived['programs']['compiler'])
            self.assertEqual(set(report['peak_kib']), labels)
            self.assertTrue(all(value > 0 for value in report['peak_kib'].values()))
            table = summary(report)
            self.assertEqual(set(table), set(PHASES))
            for phase in table.values():
                self.assertEqual(set(phase), labels)
                self.assertTrue(all(0 < p50 <= p95 for p50, p95 in phase.values()))

    def test_locked_comparisons(self):
        from xdl_tools.project import digest
        from . import BASE
        from .check import FROZEN, fingerprint, uncovered

        archive = json.loads((HERE / 'results.json').read_text())
        self.assertNotEqual(archive['programs']['compiler'], archive['programs']['jit'])
        report = archive['checks']
        self.assertEqual((report['baseline'], report['candidate']), (BASE, FROZEN))
        self.assertEqual(report['caller'], digest(HERE / 'Blend.xdl'))
        old, new = (report['migration'][name] for name in ('before', 'after'))
        self.assertEqual(new['outputs'], old['outputs'])
        self.assertEqual(new['trace'], old['trace'])
        self.assertNotEqual(new['lock'], old['lock'])
        self.assertNotEqual(new['key'], old['key'])
        self.assertEqual(set(new['imports']) - set(old['imports']), {'stdlib/std/XRoundEven.xdl'})
        self.assertEqual(report['migration']['stale_rejections'], 8)
        self.assertTrue(report['migration']['rollback'])
        self.assertEqual(report['imports']['rejected'], ['E_IMPORT', 'E_LIBRARY', 'E_LIBRARY'])
        run = report['engines']
        self.assertEqual([v['code'] for v in run['limits']], ['E_TARGET'] * 2)
        self.assertEqual([v['code'] for v in run['errors']], ['E_CONSTRAINT', 'E_PARAM', 'E_MISMATCH'])
        self.assertEqual(run['errors'][-1]['event']['index'], 8)
        self.assertEqual([len(s['reused']) for s in run['points']], [0, 2, 2, 0, 0, 0, 0])
        for point, row in zip((*POINTS, POINTS[0]), run['points'], strict=True):
            self.assertEqual(row['samples_hash'], fingerprint(expected(list(rows(*point)), 'interpreter')[:-1]))
            self.assertEqual(row['notices'], uncovered(point))
            self.assertEqual(row['params'], list(point))
        self.assertEqual(run['wide_trace'], fingerprint(expected(list(rows(*WIDE)), 'interpreter')))
