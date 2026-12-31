"""Replay independent meter transactions and score two unseen window migrations."""

from experiments.holdout import submitted
from argparse import ArgumentParser
from difflib import ndiff
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage33b.__main__ import run
from experiments.stage39c import require

from .oracle import Ledger
from .vectors import ADDR, sequence

HERE = Path(__file__).resolve().parent


def signals(s, edit):
    pins = dict(rst=int(s['reset']), req=1, wr=int(s['data'] is not None), addr=s['addr'],
                wdata=s['data'] or 0, wstrb=s['strobes'], ready=int(not s['wait']))
    if edit:
        pins.update(hw_capture=s['front'], set_fault=s['a'])
    else:
        pins.update(set_limit=s['a'], set_arrival=s['b'], hw_front=s['front'], hw_rear=s['rear'])
    return pins


def observed(ledger, s, edit):
    key, value = ledger.get(s)
    ack = not s['wait']
    pins = dict(ack=int(ack), err=int(ack and not key),
                rdata=value if ack and s['data'] is None else 0)
    if edit:
        pins.update(q_scale=ledger.gain, q_fault=ledger.limit)
    else:
        pins.update(q_gain=ledger.gain, q_limit=ledger.limit, q_arrival=ledger.arrival)
    return pins


def reference(edit):
    ledger = Ledger(edit)
    rows = []
    for s in sequence(edit):
        row = {'inputs': signals(s, edit)}
        if rows:
            row['before'] = observed(ledger, s, edit)
        ledger.advance(s)
        row['expect'] = observed(ledger, s, edit)
        rows.append(row)
    inputs = dict(rst=1, req=1, wr=1, addr=32, wdata=32, wstrb=4, ready=1)
    inputs.update({k: 32 for k in rows[0]['inputs'] if k not in inputs})
    outputs = dict(ack=1, err=1)
    outputs.update({k: 32 for k in rows[0]['expect'] if k not in outputs})
    return SimpleNamespace(top='energy' if edit else 'meter', inputs=inputs, outputs=outputs,
                           rows=rows, stats=dict(ledger.stats), params={})


def trace(exe, work, case):
    data = ''.join(json.dumps(dict(inputs=r['inputs']))+'\n' for r in case.rows)
    raw = subprocess.check_output([exe, case.top+'.xum', '--sim', '-'], text=True, cwd=work,
                                  input=data, timeout=30)
    received = list(map(json.loads, raw.splitlines()))
    summary = received.pop()
    require(summary['status'] == 'ok' and summary['samples'] == len(case.rows), summary)
    for i, (got, want) in enumerate(zip(received, case.rows, strict=True), 1):
        for label, time in (('before', 'before'), ('expect', 'after')):
            if label not in want:
                continue
            require(got[time].keys() == want[label].keys(), got[time])
            for key, value in want[label].items():
                if got[time][key] != value:
                    return dict(sample=i, addr=want['inputs']['addr'], phase=time,
                                pin=key, expected=value, actual=got[time][key])
    return None


def faults(exe, work, case):
    file = work / 'meter.xum'
    original = file.read_text()
    changes = {
        'swap': (('? hw_front :', '? hw_rear :'), ('? hw_rear :', '? hw_front :')),
        'clear_wrong_word': (('wr & at_limit ?', 'wr & at_gain ?'),),
        'ignore_wait': (('req & ready', 'req'),),
    }
    failures = {}
    for name, edits in changes.items():
        text = original
        for i, (a, _) in enumerate(edits):
            require(text.count(a) == 1, a)
            text = text.replace(a, f'PLACE{i}')
        for i, (_, b) in enumerate(edits):
            text = text.replace(f'PLACE{i}', b)
        file.write_text(text)
        first = trace(exe, work, case)
        require(first and first['pin'] == {'swap': 'rdata', 'clear_wrong_word': 'q_limit',
                                           'ignore_wait': 'ack'}[name], (name, first))
        failures[name] = first
        file.write_text(original)
        require(trace(exe, work, case) is None, 'restore')
    return failures


def check_software(work, edit, generated):
    """Compile both host headers and Rust constants against the original address plan."""
    name = 'energy' if edit else 'meter'
    layout = dict(capture=40, scale=44, fault=48) if edit else ADDR
    reset = dict(scale=9, fault=0) if edit else dict(gain=0x11223344, limit=0, arrival=0)
    constants = {k.upper()+'_OFFSET': n for k, n in layout.items()}
    # The original handwritten C/Rust client exports only SCALE_RESET;
    # FAULT's reset is checked via its Markdown contract and physical q_fault.
    exported_reset = reset if generated else {'scale': reset['scale']}
    constants.update({k.upper()+'_RESET': n for k, n in exported_reset.items()})
    c = [f'#include "{name}.h"', 'int main(void) {']
    rust = [f'include!("{name}.rs");', 'fn main() {']
    for item, value in constants.items():
        c.append(f'if ({name.upper()}_{item} != {value}) return 1;')
        rust.append(f'assert_eq!({item}, {value});')
    if not edit:
        c += ['volatile uint32_t regs[12] = {0};',
              'meter_write_gain(regs, 6); meter_clear_limit(regs, 2);',
              'if (regs[4] != 6 || regs[5] != 2) return 2;',
              'regs[6]=55; regs[10]=7; regs[11]=9;',
              'if (meter_read_front(regs)!=7 || meter_read_rear(regs)!=9 || meter_take_arrival(regs)!=55) return 3;']
        rust += ['let mut regs = [0u32;12]; let p = regs.as_mut_ptr();',
                 'unsafe {write_gain(p,6); clear_limit(p,2);}',
                 'assert_eq!((regs[4],regs[5]),(6,2));',
                 'regs[6]=55; regs[10]=7; regs[11]=9;',
                 'assert_eq!(unsafe {(read_front(p),read_rear(p),take_arrival(p))}, (7,9,55));']
    (work/'host.c').write_text('\n'.join(c+['return 0; }']))
    (work/'host.rs').write_text('\n'.join(rust+['}']))
    for tool, args in [('cc', ('-std=c11', 'host.c')), ('c++', ('-std=c++17', '-x', 'c++', 'host.c')),
                       ('rustc', ('--edition=2021', 'host.rs'))]:
        run(work, tool, *args, '-o', 'host')
        run(work, './host')
    cells = [[s.strip() for s in line.strip('|').split('|')]
             for line in (work/f'{name}.md').read_text().splitlines() if line.startswith('|')][2:]
    addresses = {row[1 if generated else 0]: int(row[0 if generated else 1], 0) for row in cells}
    initials = {row[1 if generated else 0]: int(row[5 if generated else 3], 0)
                for row in cells if row[5 if generated else 3] != '—'}
    require(addresses == layout and initials == reset, (addresses, initials))
    return dict(addresses=addresses, reset=initials, constants=constants,
                hosts=['C11', 'C++17', 'Rust 2021'])


def materialize(source, work):
    if source.is_file():
        run(Path.cwd(), sys.executable, '-m', 'xumi_tools.regmap', source, '--out', work)
    else:
        shutil.copytree(source, work)


def verify(exe, source, case):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/'active'
        materialize(source, work)
        top = case.top
        args = [exe, top+'.xum']
        score = dict(cycles=len(case.rows), accesses=case.stats,
                     software=check_software(work, top=='energy', source.is_file()))
        first = trace(exe, work, case)
        require(first is None, first)
        if source.is_file():
            output = run(work, *args, '--sim', top+'.jsonl')
            summary = json.loads(output.splitlines()[-1])
            require(summary['checked'] == summary['samples'] and summary['status'] == 'ok', summary)
            score['generated_smoke'] = summary['samples']
        if top == 'meter':
            score['first_faults'] = faults(exe, work, case)
        score['hardware'] = {fmt: hardware(work,args,case,fmt)[1] for fmt in FORMATS}
        return score


def paired(exe, arm):
    start = HERE/'edit'/arm
    end = submitted(HERE / "answers")/arm/'1'
    names = sorted(p.name for p in start.iterdir())
    require(set(p.name for p in end.iterdir()) == set(names)|{'times.txt'}, 'modified files')
    changes = []
    for name in names:
        lines = ndiff((start/name).read_text().splitlines(), (end/name).read_text().splitlines())
        changes.extend(line[0] for line in lines if line[0] in '+-')
    a,b = map(int, (end/'times.txt').read_text().splitlines())
    require(0 < b-a < 900*10**9, 'time budget')
    case = reference(True)
    if arm == 'source':
        start = start/'energy.toml'
        end = end/'energy.toml'
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/'before'
        materialize(start,work)
        failed = trace(exe,work,case)
        require(failed == dict(sample=1, addr=0, phase='after', pin='err', expected=1, actual=0), failed)
    return dict(context=names, seconds=round((b-a)/1e9,3), added=changes.count('+'),
                removed=changes.count('-'), first_original=failed, first_answer=verify(exe,end,case))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('compiler',type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    print(json.dumps(dict(meter=verify(exe,HERE/'meter.toml',reference(False)),
                          source=paired(exe,'source'), manual=paired(exe,'manual')),
                     indent=2, sort_keys=True))
