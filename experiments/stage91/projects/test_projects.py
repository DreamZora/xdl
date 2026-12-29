"""Check the archived scope, stimuli and decisions without external tools."""
import hashlib
import json
from pathlib import Path
import unittest

from .__main__ import REJECT, SOURCES, arithmetic, scan, streaming


class ProjectEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name('results.json').read_text())

    def test_sample_and_vectors(self):
        self.assertEqual(self.data['scan'], scan())
        for name in SOURCES:
            rows = list(streaming(name) if name in ('slot', 'uart', 'rle') else arithmetic(name))
            digest = hashlib.sha256(''.join(json.dumps(r) + '\n' for r in rows).encode())
            self.assertEqual(self.data[name]['rows'], len(rows))
            self.assertEqual(self.data[name]['vectors_sha256'], digest.hexdigest())

    def test_held_offer_full_replace_reset_and_drain(self):
        for name, depth in [('slot', 1), ('uart', 2), ('rle', 3)]:
            level = resets = replacements = blocked = 0
            held = None
            for i, row in enumerate(streaming(name)):
                if name == 'slot':
                    rst, valid, data, ready = (row['inputs'][k] for k in ('rst', 'offer', 'data', 'ready'))
                    valid_out = 'active'
                else:
                    rst, valid, data, ready = (row['inputs'][k] for k in
                                               ('rst', 'valid_in', 'data_in', 'ready_out'))
                    valid_out = 'valid_out'
                if i:
                    self.assertEqual(row['before'][valid_out], int(level > 0))
                if rst:
                    resets += int(level > 0)
                    level, held = 0, None
                    continue
                if held is not None:
                    self.assertEqual((valid, data), (1, held))
                full_offer = valid and level == depth
                replacements += int(full_offer and ready)
                blocked += int(full_offer and not ready)
                held = data if full_offer and not ready else None
                level += int(valid and held is None) - int(ready and level > 0)
                self.assertEqual(row['expect'][valid_out], int(level > 0))
            self.assertEqual(resets, 3)
            self.assertGreater(replacements, 0)
            self.assertGreater(blocked, 0)

    def test_decisions(self):
        for (name, tag), diagnostic in REJECT.items():
            self.assertEqual(self.data[name][tag], dict(diagnostic=diagnostic))
        for name, tag in [('pair', 'local_fn'), ('fft', 'trial'), ('fft', 'narrow'), ('conv', 'trial')]:
            self.assertIs(self.data[name][tag]['sat_equivalent'], True)
        for key in ('original', 'trial'):
            self.assertEqual(self.data['uart'][key]['caller']['short_vectors'], 33)
        for name, tag, delta in [('pair', 'local_fn', 0), ('fft', 'trial', 0), ('fft', 'narrow', 0),
                                 ('conv', 'trial', -50), ('uart', 'trial', 11),
                                 ('rle', 'trial', 0), ('slot', 'qualified', 0)]:
            case = self.data[name]
            for old, new in [(case['original'], case[tag]),
                             (case['original']['caller'], case[tag]['caller'])]:
                self.assertEqual(new['cells'] - old['cells'], delta)
                self.assertEqual(new['flip_flops'] - old['flip_flops'], 3 if name == 'uart' else 0)
