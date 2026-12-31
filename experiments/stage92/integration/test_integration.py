"""Recheck coverage and independently audit the rounding and queue oracles."""
import json
import unittest
from fractions import Fraction

from . import HERE, POINTS, WIDE, expected, mutate, pins, rows
from .check import BOUNDARIES, STATE_LIMIT


class OracleTests(unittest.TestCase):
    def test_signed_quotients_and_selected_bits(self):
        for w, f, _ in (*POINTS, *BOUNDARIES, *STATE_LIMIT, WIDE):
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
        for point in (*POINTS, *BOUNDARIES, *STATE_LIMIT, WIDE):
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
        src = (HERE / 'Blend.xum').read_text()
        self.assertNotEqual(mutate(src), src)


class AuditTests(unittest.TestCase):
    def test_release_uses_actual_state_width(self):
        from xumi_tools.project import digest
        from .check import BOUNDED, DELAY, delay_width, fingerprint, uncovered

        intermediate, current = [json.loads((HERE / name).read_text())['checks']
                                 for name in ('adoption.json', 'release.json')]
        self.assertEqual(current['direct_sources'], {**intermediate['direct_sources'], DELAY: digest(BOUNDED)})
        self.assertNotEqual(intermediate['direct_sources'][DELAY], digest(BOUNDED))
        for key in ('imports', 'caller', 'candidate', 'baseline'):
            self.assertEqual(current[key], intermediate[key])
        previous, run = intermediate['engines'], current['engines']
        self.assertEqual(run['limits'][:2], previous['limits'][:2])
        self.assertEqual(run['errors'], previous['errors'])
        self.assertEqual(run['wide_trace'], previous['wide_trace'])
        self.assertEqual([delay_width(p, False) for p in BOUNDARIES], [128, 130, 132])
        self.assertEqual([delay_width(p, True) for p in (*BOUNDARIES, *STATE_LIMIT)], [64, 65, 66, 128, 130])
        points = (*POINTS, *BOUNDARIES, *STATE_LIMIT)
        self.assertEqual(run['orc_points'], [list(p) for p in points[:-1]])
        refusal, = run['limits'][2:]
        self.assertEqual((refusal['code'], refusal['instance']), ('E_TARGET', 'Blend.pipe'))
        self.assertIn('got 130 bits', refusal['message'])
        for point, row in zip((*points, POINTS[0]), run['points'], strict=True):
            self.assertEqual(row['params'], list(point))
            self.assertEqual(row['samples'], 64)
            self.assertEqual(row['samples_hash'], fingerprint(expected(list(rows(*point)), 'interpreter')[:-1]))
            self.assertEqual(row['notices'], uncovered(point))
        for prior, row in zip(previous['points'][:-1], run['points']):
            self.assertEqual(row['samples_hash'], prior['samples_hash'])
            self.assertNotEqual(row['artifacts'], prior['artifacts'])

    def test_adopted_mask_and_shift_boundary(self):
        from xumi_tools.project import digest
        from .check import LIBRARY, MASK, OPTIMIZED, fingerprint, uncovered

        old, new = [json.loads((HERE / name).read_text())['checks']
                    for name in ('results.json', 'adoption.json')]
        self.assertEqual(new['direct_sources'][MASK], digest(OPTIMIZED))
        self.assertNotEqual(new['direct_sources'][MASK], digest(LIBRARY / MASK))
        for path, sha in new['direct_sources'].items():
            if path != MASK:
                self.assertEqual(sha, digest(LIBRARY / path))
        for key in ('imports', 'caller', 'candidate', 'baseline'):
            self.assertEqual(new[key], old[key])
        run = new['engines']
        self.assertEqual(run['limits'][:2], old['engines']['limits'])
        self.assertEqual(run['errors'], old['engines']['errors'])
        self.assertEqual(run['wide_trace'], old['engines']['wide_trace'])
        for row, width in zip(run['limits'][2:], (130, 132), strict=True):
            self.assertEqual((row['code'], row['instance']), ('E_TARGET', 'Blend.pipe'))
            self.assertIn(f'got {width} bits', row['message'])
        for point, data in zip((*POINTS, *BOUNDARIES, POINTS[0]), run['points'], strict=True):
            self.assertEqual(data['params'], list(point))
            self.assertEqual(data['notices'], uncovered(point))
            self.assertEqual(data['samples_hash'], fingerprint(expected(list(rows(*point)), 'interpreter')[:-1]))
        for data, prior in zip(run['points'], old['engines']['points'][:-1]):
            self.assertEqual(data['samples_hash'], prior['samples_hash'])
            self.assertNotEqual(data['artifacts'], prior['artifacts'])

    def test_port_size_change_requires_matching_netmap(self):
        from copy import deepcopy
        from .__main__ import compare

        old, new = [json.loads((HERE / name).read_text()) for name in ('results.json', 'adoption.json')]
        checks = deepcopy(old['checks'])
        checks['migration'] = deepcopy(new['checks']['migration'])
        compare(old, checks, new['programs'], new)
        for side in ('before', 'after'):
            outputs = checks['migration'][side]['outputs']
            old_outputs = old['checks']['migration'][side]['outputs']
            self.assertEqual({k for k in outputs if outputs[k] != old_outputs[k]}, {'sv', 'netmap'})
            outputs['netmap'] = old_outputs['netmap']
        with self.assertRaises(ValueError):
            compare(old, checks, new['programs'], new)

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
        from xumi_tools.project import digest
        from . import BASE
        from .check import FROZEN, fingerprint, uncovered

        archive = json.loads((HERE / 'results.json').read_text())
        self.assertNotEqual(archive['programs']['compiler'], archive['programs']['jit'])
        report = archive['checks']
        self.assertEqual((report['baseline'], report['candidate']), (BASE, FROZEN))
        self.assertEqual(report['caller'], digest(HERE / 'Blend.xum'))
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
