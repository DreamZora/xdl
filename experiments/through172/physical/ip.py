"""Exercise the RTL shipped to consumers, with assertions disabled during synthesis."""
from shutil import copyfile

from experiments.stage33b.__main__ import run
from experiments.stage170.cases import cases
from .fixture import Design


fixed = {'fixed_history': 'capture', 'fixed_multi': 'relay'}
names = tuple(fixed)


def design(top, inputs, outputs, rows, parameters=''):
    points = [(r['inputs'], r['expect'], r.get('before')) for r in rows]
    return Design(top, ('clk',), inputs, outputs, points, parameters=parameters)


def build(work, compiler, key):
    case = next(c for c in cases() if c.top == fixed[key])
    for filename, text in case.files.items():
        (work/filename).write_text(text)
    required = [arg for rule in case.rules for arg in ('--require', rule)]
    run(work, compiler, 'export', *case.args, '--format', 'sv', '--out', 'bundle',
        '--example', 'example.v', *required)
    copyfile(work/'bundle/design.sv', work/'dut.sv')
    return design(case.top, case.inputs, case.outputs, case.rows)
