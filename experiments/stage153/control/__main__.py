"""Host check for the shared controller, all hardware exports and a real IP swap."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang import require, word
from experiments.stage92.delay import Case
from experiments.stage143memory.hardware import hardware
from .oracle import SIZES, oracle, text

HERE = Path(__file__).resolve().parent
OUTPUTS = dict(ack=1, owner=1, fault=1, value=4)


def command(exe, size, external=False):
    target = 'ip/head_counter.xum' if external else 'head_counter.xum'
    return [exe, 'control.xum', '--lib', 'bucket.xum', '--lib', 'grant.xum',
            '--lib', target, '-P', f'N={size}']


def capture(work, args, status=0):
    proc = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=90)
    require(proc.returncode == status, (args, proc.returncode, proc.stderr[-300:], proc.stdout[-300:]))
    return proc


def test(work, cmd, name, rows, engine):
    proc = capture(work, [*cmd, '--engine', engine, '--sim', f'{name}.jsonl'])
    trace = [json.loads(s) for s in proc.stdout.splitlines()]
    require(trace.pop() == dict(checked=len(rows), engine=engine, status='ok', samples=len(rows)), name)
    for i, (step, row) in enumerate(zip(trace, rows, strict=True), 1):
        require(step == dict(sample=i, before=row.get('before'), after=row['expect']), (i, step, row))


def inventory(work, cmd, n, external):
    ir = json.loads(capture(work, [*cmd, '--emit', 'ir']).stdout)['definitions']
    require(set(ir) == {'control', 'bucket', 'head_counter', 'grant'}, tuple(ir))
    direct = {k: v['definition'] for k, v in ir['control']['instances'].items()}
    expected = {'arb': 'grant', 'first': 'head_counter'}
    expected.update({f'rest$gen${i}': 'bucket' for i in range(n - 1)})
    require(direct == expected, direct)
    wrapper = ir['head_counter']
    if external:
        require(wrapper['source'] == 'ip/head_counter.xum' and not wrapper.get('instances'), wrapper)
    else:
        require(wrapper['instances']['count']['definition'] == 'bucket', wrapper)
    bits = {key: sum(s['width'] for s in item['signals'].values() if s['role'] == 'register')
            for key, item in ir.items()}
    require(bits == dict(control=0, bucket=4, grant=1, head_counter=4 if external else 0), bits)
    return dict(children=len(direct) + len(wrapper.get('instances', {})),
                definitions=len(ir), register_bits=4*n+1)


def design(work, name, n, rows):
    size = (n - 1).bit_length()
    inputs = dict(clk=1, rst=1, allow=1, req_a=1, req_b=1, idx_a=size, idx_b=size, inc_a=4, inc_b=4)
    # At time 0 initialize the clock low without a request. Only the reset
    # edge and its post-state are observable in the first sample.
    levels = [(dict.fromkeys(inputs, 0), {key: '0' * width for key, width in OUTPUTS.items()})]
    for row in rows:
        for clk, phase in enumerate(('before', 'expect')):
            if phase in row:
                expected = {k: word(row[phase][k], w) for k, w in OUTPUTS.items()}
                levels.append((dict(clk=clk, **row['inputs']), expected))
    return Case(name, 'control', (work/'control.xum').read_text(), inputs, OUTPUTS, {'N': n}, levels, {})


def edits(work, exe):
    cmd = [*command(exe, 3), '--sim', 'default.jsonl']
    for file, original, broken, bad in (
            ('bucket.xum', 'count +% step_in', 'count -% step_in', 7),
            ('control.xum', 'hit[0], step_in = delta', 'hit[0], step_in = inc_a', 3)):
        path = work/file
        src = path.read_text()
        require(src.count(original) == 1, file)
        path.write_text(src.replace(original, broken))
        proc = capture(work, cmd, 1)
        require(f'E_MISMATCH: sample 5 phase=after signal=value expected=9 actual={bad}' in proc.stderr
                and len(proc.stdout.splitlines()) == 4, proc.stderr)
        path.write_text(src)
        test(work, command(exe, 3), 'default', oracle(3)[0], 'interpreter')
        print(file, 'sample 5 expected=9 actual=', bad, 'restored')


def replacement(work, exe):
    args = [exe, 'rtl_ip', *command(exe, 3, True)[1:], '--instance', 'control.first',
            '--manifest', 'ip/ip.toml', '--yosys', shutil.which('yosys')]
    checked = json.loads(capture(work, [*args, '--write-lock', 'ip.lock']).stdout)
    require(checked['status'] == 'checked', checked)
    simulate = [*args, '--sim', 'default.jsonl', '--iverilog', shutil.which('iverilog'),
                '--vvp', shutil.which('vvp'), '--out', 'bound.v']
    path = work/'ip/external.v'
    src = path.read_text()
    path.write_text(src.replace('q + step_in', "q + {1'b0,step_in[2:0]}"))
    stale = capture(work, [*simulate, '--lock', 'ip.lock'], 2)
    require('E_LOCK' in stale.stdout + stale.stderr, stale)
    fault = json.loads(capture(work, simulate, 1).stdout)
    first = fault['first']
    require(fault['status'] == 'mismatch' and not (work/'bound.v').exists(), fault)
    require((first['sample'], first['phase'], first['signal'], first['expected'], first['actual']) ==
            (5, 'after', 'value', 9, 1), first)
    path.write_text(src)
    good = json.loads(capture(work, [*simulate, '--lock', 'ip.lock']).stdout)
    require((good['status'], good['instance'], good['samples'], good['simulation']) ==
            ('sampled', 'control.first', 94, 'interpreter+external'), good)
    capture(work, ['iverilog', '-g2012', '-s', 'control', '-tnull', 'bound.v', 'ip/external.v'])
    print('control.first', first, 'restored', good['samples'])


def limit(work, exe):
    # Pulse the highest counter, its neighbor, then read the highest again.
    last = 16383
    def offer(idx, amount, prior, new, rst=0):
        def observed(v):
            return dict(ack=1, owner=0, fault=0, value=v)
        row = dict(inputs=dict(rst=rst, allow=1, req_a=1, req_b=0, idx_a=idx, idx_b=0,
                               inc_a=amount, inc_b=0), expect=observed(new))
        if not rst:
            row['before'] = observed(prior)
        return row
    rows = [offer(last, 2, 0, 0, 1), offer(last, 9, 0, 9), offer(last-1, 4, 0, 4),
            offer(last, 8, 9, 1), offer(last-1, 0, 4, 4)]
    (work/'boundary.jsonl').write_text(text(rows))
    bad = capture(work, [*command(exe, last+2), '--emit', 'signature'], 1)
    require('E_LIMIT: static generation exceeds 65536 bindings at j=16383' in bad.stderr
            and not bad.stdout, bad.stderr)
    test(work, command(exe, last+1), 'boundary', rows, 'interpreter')
    print('expansion: N=16385 rejected; N=16384 last two addresses, 5 samples passed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--jit', action='store_true', help='also select LLVM ORC')
    parser.add_argument('--hardware', action='store_true', help='run Yosys, Icarus and external RTL')
    parser.add_argument('--scale', action='store_true', help='probe static binding capacity')
    options = parser.parse_args()
    exe = options.compiler.resolve(strict=True)
    with TemporaryDirectory() as temp:
        work = Path(temp)
        for source in HERE.glob('*.xum'):
            shutil.copy(source, work)
        shutil.copytree(HERE/'ip', work/'ip')
        for name, n in list(SIZES.items()) + [('external', 3)]:
            external = name == 'external'
            fixture = 'default' if external else name
            rows, counts = oracle(n)
            require(text(rows) == (HERE/f'{fixture}.jsonl').read_text(), fixture)
            (work/f'{fixture}.jsonl').write_text(text(rows))
            cmd = command(exe, n, external)
            shape = inventory(work, cmd, n, external)
            engines = ('interpreter', 'orc') if options.jit else ('interpreter',)
            for engine in engines:
                test(work, cmd, fixture, rows, engine)
            print(name, shape, len(rows), counts, engines, flush=True)
            if options.hardware:
                cost = hardware(work, cmd, design(work, name, n, rows))
                require(all(v['flops'] == 4*n+1 for v in cost.values()), cost)
                print(cost, flush=True)
        edits(work, exe)
        if options.scale:
            limit(work, exe)
        if options.hardware:
            replacement(work, exe)


if __name__ == '__main__':
    main()
