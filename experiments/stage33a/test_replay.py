"""Offline replay of the compressed pin trace and controlled failures."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..r8.board.route import file_hash
from .physical import ram_init, write_view
from .pins import inspect

HERE = Path(__file__).resolve().parent


class PinReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/'results.json').read_text())
        cls.rows = [row for count, row in cls.data['runs'] for _ in range(count)]
        cls.text = '\n'.join([*cls.rows, 'PASS', ''])

    def test_all_views(self):
        self.assertEqual(len(self.rows), 43538)
        actual = inspect(self.text)
        self.assertEqual(self.data['simulation'], {k: actual for k in ('rtl', 'mapped', 'packed')})
        for name in ('pins.sv', 'carry.sv'):
            self.assertEqual(file_hash(HERE/name), self.data['probes'][name])
        self.assertEqual(file_hash(HERE/'board.sv'), self.data['files']['board.sv'])

    def change(self, index, bit, value, reason):
        rows = self.rows.copy()
        row = rows[index]
        self.assertNotEqual(row[bit], value)
        rows[index] = row[:bit] + value + row[bit+1:]
        with self.assertRaisesRegex(ValueError, reason):
            inspect('\n'.join([*rows, 'PASS', '']))

    def test_restart_and_pad(self):
        self.change(0, 1, '0', 'gpio')                # Pulldown hides failure to release.
        self.change(20+431, 1, '1', 'gpio')           # No X during opposing drive.
        self.change(20+256, 2, '0', 'interrupt 257')
        self.change(20+9440+6, 0, '0', 'reset-0')     # Interrupted frame survived reset.
        self.change(len(self.rows)-2000+686, 4, '0', 'short 687')

    def test_receiver_checks_after_done(self):
        restart = 20+9440+6+20+6
        self.change(restart+10380, 0, '1', 'uart_tx')
        self.change(restart+11380+900, 0, '0', 'uart_tx')
        self.change(restart+15999, 0, '0', 'uart_tx')
        self.change(restart+15999, 3, '0', 'restart 16000')
        for text in (self.text[:-5], self.text+'PASS\n'):
            with self.assertRaisesRegex(ValueError, 'PASS'):
                inspect(text)

    def test_model_boundary(self):
        carry = self.data['carry']
        self.assertTrue(all(x[0] == 'z' for x in carry['original']))
        self.assertEqual(carry['corrected'], [f'{i.bit_count():02b}' for i in range(8)])
        self.assertEqual(self.data['raw']['missing'], dict(DCCA=2, TRELLIS_RAMW=514))
        for kind, wires in [('CLKDIVF', {}), ('DCCA', dict(CLKI=[1], CLKO=[2], CE=[3]))]:
            with self.subTest(kind=kind), TemporaryDirectory() as base:
                cell = dict(type=kind, connections=wires, parameters={})
                desc = dict(modules=dict(top=dict(ports={}, cells=dict(probe=cell))))
                (Path(base)/'physical.json').write_text(json.dumps(desc))
                with self.assertRaises(ValueError):
                    write_view(Path(base))

    def test_ram_permutation(self):
        order = ram_init('0123456789abcdef')
        self.assertEqual(order, '082a4c6e193b5d7f')
        self.assertEqual(ram_init(order), '0123456789abcdef')
        self.assertEqual(self.data['memory'], dict(memories=514, lanes=2056, unused_lanes=1536))
