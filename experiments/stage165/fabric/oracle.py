"""Check an actual switch submission without requiring matching local symbol names."""
import json
from pathlib import Path
import subprocess

from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate

from .traffic import model, pins


HERE = Path(__file__).resolve().parent
CONFIGS = ((8, 5), (1, 1), (13, 7))
TOP = 'switchboard'
SOURCES = [TOP+'.xdl', *(v for p in sorted((HERE/'project').glob('*.xdl'))
                        if p.stem != TOP for v in ('--lib', p.name))]


def require(condition, context):
    if not condition:
        raise AssertionError(context)


def call(work, cmd, stdin=None, reject=False):
    result = subprocess.run(cmd, cwd=work, input=stdin, capture_output=True,
                            timeout=60, text=True)
    if reject:
        require(result.returncode != 0 and 'E_CONSTRAINT' in result.stderr,
                ('invalid MODE must fail', result.stderr[:300]))
    else:
        require(result.returncode == 0, (cmd[1], result.stderr[:500]))
    return result.stdout


def replay(work, cmd, rows, engine='interpreter'):
    text = ''.join(json.dumps(row, separators=(',', ':'))+'\n' for row in rows)
    out = call(work, [*cmd, '--sim', '-', '--engine', engine], stdin=text)
    trace = [json.loads(line) for line in out.splitlines()]
    summary = trace.pop()
    require(summary == dict(checked=len(rows), samples=len(rows), engine=engine, status='ok'),
            summary)
    for n, (row, got) in enumerate(zip(rows, trace, strict=True), 1):
        require(got == dict(sample=n, before=row.get('before'), after=row['expect']),
                (n, row, got))


def port_types(defn):
    return {k: {name: obj['type'] for name, obj in defn['signature'][k].items()}
            for k in ('inputs', 'outputs')}


def inventory(work, cmd, task, w, cw):
    """Inspect actual children rather than count definitions as instances."""
    ir = json.loads(call(work, [*cmd, '--emit', 'ir']))
    defs = ir['definitions']
    top = defs[TOP]
    frozen = json.loads(call(HERE/'project', [*cmd, '--emit', 'ir']))['definitions']
    expected_ports = {d['module']: port_types(d) for d in frozen.values()}
    if task == 'refactor':
        expected_ports['outbox'] = dict(
            inputs=dict(clk='clock', rst='bit', pop='bit', push='bit', offer=f'uint[{w+2}]'),
            outputs=dict(ready='bit', live='bit', parcel=f'uint[{w+2}]'))
    if task == 'feature':
        expected_ports['schedule']['inputs']['urgent'] = 'uint[3]'
    require(top['parameters'] == dict(W=w, CW=cw), 'top parameters')
    bits = 0
    children = 0

    def check(node, expected, registers):
        nonlocal bits, children
        instances = node.get('instances', {})
        found = {k: defs[v['definition']] for k, v in instances.items()}
        require({k: d['module'] for k, d in found.items()} == expected,
                ('instance map', node['module'], list(found)))
        require(port_types(node) == expected_ports[node['module']], ('port contract', node['module']))
        regs = sorted(obj['width'] for obj in node['signals'].values() if obj['role'] == 'register')
        same = sum(regs) == sum(registers) if task == 'fix' else regs == sorted(registers)
        require(same, ('state widths', node['module'], regs, registers))
        children += len(found)
        bits += sum(regs)
        return found

    ports = ('north', 'east', 'south')
    ledgers = [f'ledger$gen${i}' for i in range(3)]
    instances = check(top, {**dict.fromkeys('abc', 'unicast'), **dict.fromkeys(ports, 'endpoint'),
                            **dict.fromkeys(ledgers, 'tally')}, [])
    for k in 'abc':
        check(instances[k], {}, [])
    for k in ledgers:
        check(instances[k], {}, [cw])
    for port in ports:
        endpoint = instances[port]
        local = check(endpoint, dict(arb='schedule', slot='outbox'), [])
        check(local['arb'], {}, [2])
        if task == 'feature':
            mode = 2 if port == 'east' else 1
            require(endpoint['parameters'].get('MODE') == mode, ('MODE', port))
        check(local['slot'], {}, [1, w + 2] if task == 'refactor' else [1, 3, w])
    return dict(children=children, definitions=len(defs), register_bits=bits)


def probe_priority(work, exe):
    cmd = [exe, 'endpoint.xdl', '--lib', 'schedule.xdl', '--lib', 'outbox.xdl']
    sig = json.loads(call(work, [*cmd, '--emit', 'signature']))
    require(sig['parameters']['MODE'] == 1, 'MODE default')
    call(work, [*cmd, '-P', 'MODE=3'], reject=True)
    # Supply urgent bits even on inactive lanes; a vacant urgent source must
    # never win or block normal traffic.
    cursor, rows = 0, []
    for waiting in range(8):
        for urgent in range(8):
            for enable in (0, 1, 1, 1):
                def choice():
                    eligible = (waiting & urgent) or waiting
                    for delta in range(3):
                        bit = 1 << ((cursor + delta) % 3)
                        if enable and (eligible & bit):
                            return bit
                    return 0

                inputs = dict(rst=int(not rows), enable=enable, urgent=urgent,
                              ra=waiting & 1, rb=waiting >> 1 & 1, rc=waiting >> 2)
                row = dict(inputs=inputs)
                winner = choice()
                if rows:
                    row['before'] = dict(pick=winner)
                if winner:
                    cursor = winner.bit_length() % 3
                row['expect'] = dict(pick=choice())
                rows.append(row)
    replay(work, [exe, 'schedule.xdl'], rows)
    return len(rows)


def probe_outbox(work, exe, w):
    # Spare fourth code included: outbox transports opaque bits, no decode.
    held, rows = None, []
    for index in range(4):
        for pop, push in ((0, 1), (0, 0), (1, 1), (1, 0), (1, 0)):
            word = index << w | ((7*len(rows)+1) % (1 << w))

            def state():
                return dict(ready=int(held is None or pop), live=int(held is not None),
                            parcel=held or 0)

            row = dict(inputs=dict(rst=int(not rows), pop=pop, push=push, offer=word))
            if rows:
                row['before'] = state()
                held = word if push else None if pop else held
            row['expect'] = state()
            rows.append(row)
    replay(work, [exe, 'outbox.xdl', '-P', f'W={w}'], rows)
    return len(rows)


def exports(work, cmd, rows, w, cw):
    inputs, outputs = pins(w, cw)
    (work/'bench.v').write_text(testbench(inputs, outputs, TOP, rows))
    (work/'rows.txt').write_text(''.join(''.join(pack(r['inputs'], inputs))+'\n' for r in rows))
    expected = [(n, phase, pack(row[phase], outputs)) for n, row in enumerate(rows, 1)
                for phase in ('before', 'expect') if phase in row]
    cost = {}
    for fmt in FORMATS:
        cost[fmt], files = gate_cost(work, cmd, TOP, fmt, inputs, outputs)
        for file in files:
            actual = simulate(work, file, TOP)
            require(len(actual) == len(expected), (fmt, file, len(actual), len(expected)))
            for (n, phase, values), line in zip(expected, actual, strict=True):
                for signal, want, got in zip(outputs, values, line.split(), strict=True):
                    require(want == got, (fmt, file, n, phase, signal, want, got))
    return cost


def evaluate(exe, task, work, *, original=False, orc=False, hardware=False):
    result = {}
    if task == 'feature' and not original:
        result['schedule_samples'] = probe_priority(work, exe)
    for w, cw in CONFIGS:
        cmd = [exe, *SOURCES, '-P', f'W={w}', '-P', f'CW={cw}']
        design = 'base' if original else task
        rows, stats = model(design, w, cw, lost_pair=original and task == 'fix')
        replay(work, cmd, rows)
        if orc:
            replay(work, cmd, rows, 'orc')
        entry = dict(samples=len(rows), **stats, **inventory(work, cmd, design, w, cw))
        if design == 'refactor':
            entry['outbox_samples'] = probe_outbox(work, exe, w)
        if hardware:
            entry['costs'] = exports(work, cmd, rows, w, cw)
        result[f'{w}/{cw}'] = entry
    return result


def score(exe, task, work, *, orc=False, hardware=False):
    try:
        return evaluate(exe, task, work, orc=orc, hardware=hardware)
    except (KeyError, ValueError) as exc:
        raise AssertionError((task, 'invalid candidate structure or output', str(exc))) from exc
