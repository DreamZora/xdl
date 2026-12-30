"""Exercise the RTL shipped to consumers, with assertions disabled during synthesis."""
from shutil import copyfile

from experiments.stage33b.__main__ import run
from experiments.stage170.cases import cases as fixed_cases
from experiments.stage171.cases import SOURCES, cases as parameter_cases
from experiments.stage171.receiver import overrides
from .fixture import Design


fixed = {'fixed_history': 'capture', 'fixed_multi': 'relay'}
configurations = {'fixed_blink': 'third', 'param_blink': 'third',
                  'param_history': 'mix', 'param_wide': 'wide'}
names = (*fixed, *configurations)


def build(work, compiler, key):
    parameters = ''
    if key in fixed:
        case = next(c for c in fixed_cases() if c.top == fixed[key])
        for filename, text in case.files.items():
            (work/filename).write_text(text)
        required = [arg for rule in case.rules for arg in ('--require', rule)]
        args = [*case.args, '--example', 'example.v', *required]
    else:
        case = next(c for c in parameter_cases() if c.name == configurations[key])
        source = SOURCES[case.top]
        copyfile(source, work/source.name)
        if key == 'fixed_blink':
            args = [source.name]
            for name, value in case.params.items():
                args.extend(('-P', f'{name}={value}'))
        else:
            # Only the receiving socket selects the dimensions and layout.
            args = [source.name, '--parametric']
            parameters = f'#({overrides(case.params)})'
    run(work, compiler, 'export', *args, '--format', 'sv', '--out', 'bundle')
    copyfile(work/'bundle/design.sv', work/'dut.sv')
    inputs = {k: w for k, w in case.inputs.items() if k != 'clk'}
    points = [(r['inputs'], r['expect'], r.get('before')) for r in case.rows]
    return Design(case.top, ('clk',), inputs, case.outputs, points, parameters=parameters)
