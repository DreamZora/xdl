"""Change only the word representation, preserving the original port policy."""
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require, word
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware, interpreted
from experiments.stage132.__main__ import coefficients, synchronous

HERE = Path(__file__).resolve().parent
PUBLIC = HERE / 'public'


def minimal():
    inputs = dict(clk=1, rst=1, data=3, mask=3, we=1, re=1)
    rows = []
    q = 'xxx'

    def cycle(rst, data, mask, we, re, result):
        nonlocal q
        base = dict(rst=rst, data=data, mask=mask, we=we, re=re)
        rows.append((dict(base, clk=0), dict(q=q)))
        q = word(result, 3)
        rows.append((dict(base, clk=1), dict(q=q)))

    cycle(1, 7, 7, 1, 1, 0)
    for initial, new, mask in product(range(8), repeat=3):
        # Set all three bits, patch them independently, then read back
        # after a reset edge that must neither write nor clear the array.
        updated = sum((1 << i) for i in range(3)
                      if ((new if mask & (1 << i) else initial) >> i) & 1)
        cycle(0, initial, 7, 1, 0, int(q, 2))
        cycle(0, new, mask, 1, 1, updated)
        cycle(1, 7, 7, 1, 1, 0)
        cycle(0, 7, 7, 0, 1, updated)
    return Case('minimal', 'minimal', (PUBLIC/'minimal.xdl').read_text(), inputs, dict(q=3),
                {}, rows, dict(initial_data_mask=512))


def replay(work, cmd, job):
    diff = compare(job.rows, interpreted(work, cmd, job))
    require(not diff, (job.name, diff))
    for fmt, flag in (('sv', '-g2012'), ('v', '-g2005')):
        (work/'source').write_text(call(work, *cmd, '--emit', fmt))
        call(work, 'iverilog', flag, '-s', job.top, '-tnull', 'source')
    return hardware(work, cmd, job)


def paired(compiler, job, kind, width, faulty):
    report = dict(events=len(job.rows), counts=job.counts)
    plain = 'explicit' if job.top == 'minimal' else job.top
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for arm, text, root in (
            ('packed', (PUBLIC/f'{plain}.xdl').read_text(), PUBLIC),
            ('typed', job.source, HERE.parent/'lib'),
        ):
            file = work/f'{job.top}.xdl'
            file.write_text(text)
            cmd = [compiler, file.name]
            if job.top == 'routing':
                cmd += ['--library-root', root, '--library-root', HERE.parents[2]/'stdlib']
            data = json.loads(call(work, compiler, 'memory', *cmd[1:]))
            bank, = data['banks']
            require(bank['word']['type'] == (kind if arm == 'typed' else f'uint[{width}]'), bank)
            report[arm] = replay(work, cmd, replace(job, source=text))
            if arm == 'typed':
                old, new = faulty
                require(text.count(old) == 1, old)
                file.write_text(text.replace(old, new))
                fault = compare(job.rows, interpreted(work, cmd, job))
                require(fault, (job.top, 'escaped mutation'))
                report['fault'] = fault
                file.write_text(text)
                require(not compare(job.rows, interpreted(work, cmd, job)), 'failed recovery')
    return report


def check(compiler):
    return {
        'minimal': paired(compiler, minimal(), 'Cell', 3, (', we, mask)', ', we, 7)')),
        'routing': paired(compiler, synchronous('routing'), 'Route', 8,
                          ('< 0', '> 0')),
        'coefficients': paired(compiler, coefficients(), 'Pair', 10,
                               ('active.odd : active.even', 'active.even : active.odd')),
    }
