"""Offline reconciliation of the independent edits, timing pairs and hardware."""
from pathlib import Path
import unittest

from ...evidence import read_json
from .hold.case import snapshots
from .public import conv, irq
from .replay import TARGETS

REVISION = '3ab5b59ecb79bbafc2335db05b22b48416b9061576d3406ad3ee997e02ce6f27'
DATA = Path('docs/measurements/stage-93/increment')
TASKS = {'irq': irq, 'conv': conv, 'hold': snapshots}


def load(name):
    return read_json(REVISION, DATA / f'{name}.json')


def recorded_name(name):
    # The archived lock and diagnostic use the original file suffix.
    if not name.endswith('.xum'):
        raise ValueError(f'expected a Xumi input: {name}')
    return name.removesuffix('.xum') + '.xdl'


class Increment(unittest.TestCase):
    def test_snapshots_and_pairs(self):
        for name, make in TASKS.items():
            cases, data = list(make()), load(name)
            self.assertEqual(cases[-1], dict(cases[0], name='restore'))
            self.assertEqual(data['workload'], name)
            for mode, count in [('delivery', 7), ('edit', 101)]:
                self.assertEqual(list(data[mode]), [s['name'] for s in cases])
                for s in cases:
                    label = s['name']
                    with self.subTest(workload=name, step=label, mode=mode):
                        row = data[mode][label]
                        for side in ['cold', 'warm']:
                            self.assertEqual(len(row[side]), count)
                            for ns, rss, peak in row[side]:
                                self.assertGreater(ns, 0)
                                self.assertGreater(rss, 0)
                                self.assertGreaterEqual(peak, rss)
                        for k in ('outcome', 'samples', 'diagnostic', 'rebuilt', 'reused', 'plan_reused'):
                            self.assertEqual(row.get(k), data['delivery'][label].get(k))
                        self.assertEqual(row['outcome'], s.get('error', 'ok'))
                        if s.get('error') == 'E_NAME':
                            self.assertEqual(row['samples'], 0)
                            self.assertEqual(row['diagnostic']['primary']['file'], recorded_name(s['primary']))
                        elif s.get('error') == 'E_MISMATCH':
                            event = s['event']
                            self.assertEqual(row['samples'], event['index'] - 1)
                            for key, expected in event.items():
                                self.assertEqual(row['diagnostic']['event'][key], expected)
                        else:
                            self.assertEqual(row['samples'], len(s['rows']))
                            self.assertEqual(row['plan_reused'], not row['rebuilt'])

    def test_dependency_edits_and_rollback(self):
        for name, make in TASKS.items():
            report = load(name)['delivery']
            pinned = None
            for s in make():
                row = report[s['name']]
                lock = row['lock']
                if pinned:
                    changed = [recorded_name(p) for p, text in s['files'].items()
                               if p != s['top'] and pinned[p] != text]
                    self.assertEqual(lock['changed'], sorted(changed))
                    self.assertEqual(lock['stale'], bool(changed))
                if 'error' in s:
                    self.assertFalse(lock['published'])
                else:
                    self.assertEqual(row['children'], s['children'])
                    self.assertEqual(row['files'], len(s['files']))
                    self.assertEqual(len(row['rebuilt'] + row['reused']), row['definitions'])
                    self.assertEqual(lock['published'], not pinned or lock['stale'])
                    pinned = s['files']
            self.assertEqual(set(report['restore']['lock']['packages'].values()), {'reused'})
            self.assertEqual(report['restore']['bytes'], report['baseline']['bytes'])

    def test_exports_and_fault_witnesses(self):
        hardware = load('hardware')
        self.assertEqual(hardware.keys(), TASKS.keys())
        for name, make in TASKS.items():
            report = load(name)['delivery']
            seen = []
            labels = []
            for s in make():
                if s.get('error') == 'E_NAME':
                    continue
                key = (s['files'], s['params'], s['rows'])
                if key in seen:
                    continue
                seen.append(key)
                labels.append(s['name'])
                hw = hardware[name][s['name']]
                self.assertEqual(set(hw['bytes']), set(TARGETS))
                if 'error' in s:
                    self.assertEqual(hw['first_mismatch'], s['event'])
                else:
                    self.assertEqual(hw['samples'], len(s['rows']))
                    self.assertEqual(hw['bytes'], report[s['name']]['bytes'])
            self.assertEqual(list(hardware[name]), labels)
