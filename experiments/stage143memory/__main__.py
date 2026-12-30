"""Exercise mixed-width memory banks and both ORC execution modes."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage78lang import require
from experiments.stage92.delay import Case
from experiments.stage132.score.hardware import hardware
from experiments.stage141hold.__main__ import compare, encode, trace
from experiments.stage141ram.__main__ import direct

from .oracle import PATCH_INPUTS, PATCH_OUTPUTS, SNAP_INPUTS, initial, patch, snapshot

HERE = Path(__file__).resolve().parent
IMAGES = {'COEFF': 'coeff.hex', 'LEVEL': 'level.hex'}


def values(bits):
    return {pin: None if 'x' in v else int(v, 2) for pin, v in bits.items()}


def planes(bits):
    return {pin: dict(value=int(v.replace('x', '0'), 2),
                      known=int(''.join('0' if b == 'x' else '1' for b in v), 2))
            for pin, v in bits.items()}


def samples(rows):
    for i in range(0, len(rows), 2):
        pins, before = rows[i]
        spec = dict(inputs={k: v for k, v in pins.items() if k != 'clk'},
                    expect=values(rows[i + 1][1]))
        if i:
            spec['before'] = values(before)
        yield spec


def events(run, engine, cmd, rows):
    records = [dict(inputs=pins, expect=values(bits)) for pins, bits in rows]
    actual = run(*cmd, '--engine', engine, '--events', '-', '--known-bits', data=encode(records).encode())
    want = [dict(event=i, after=planes(bits)) for i, (_, bits) in enumerate(rows, 1)]
    want.append(dict(events=len(rows), checked=len(rows), engine=engine, status='ok'))
    compare(list(map(json.loads, actual.splitlines())), want)
    return records


def session(root, run, engine, case, frames, images):
    mode = 'sim' if case.top == 'patch' else 'events'
    request = dict(version=1, top=case.top + '.xdl', engine=engine, images=images)
    valid = request | {mode: 'valid'}
    (root/'valid').write_text(encode(frames))
    if mode == 'sim':
        fault = 39
        broken = frames[:fault]
        row = broken[-1]
        value = row['before']['fresh']
        require(value >> 256 == 1, "high bit not exercised")
        broken[-1] = dict(row, before=dict(row['before'], fresh=value ^ (1 << 256)))
    else:
        fault = 4
        broken = frames[:fault]
        for i in (2, 3):
            row = broken[i]
            broken[i] = dict(row, inputs=dict(row['inputs'], mask=1 << 511))
    (root/'wrong').write_text(encode(broken) + '{\n')
    sequence = encode([valid, request | {mode: 'wrong'}, valid]).encode()
    replies = run('--session-v1', data=sequence, status=1)
    first, rejected, recovered = map(json.loads, replies.splitlines())
    require(first['ok'] and not first['plan_reused'] and recovered['ok'] and recovered['plan_reused'],
            'unexpected cold or reused plan')
    expected = trace(frames, mode, engine)
    compare(first['trace'], expected)
    compare(recovered['trace'], expected)
    compare(rejected['trace'], expected[:fault-1])
    diagnostic = rejected['diagnostic']
    require(not rejected['ok'] and diagnostic['event']['index'] == fault, diagnostic)
    if mode == 'sim':
        event = dict(kind='sample', index=fault, phase='before', signal='fresh',
                     inputs=row['inputs'], actual=value, expected=value ^ (1 << 256))
        require(diagnostic['code'] == 'E_MISMATCH' and diagnostic['event'] == event, diagnostic)
    else:
        require(diagnostic['code'] == 'E_RAM_COLLISION' and 'table at address 0' in diagnostic['message'],
                diagnostic)
    return dict(code=diagnostic['code'], index=fault, restored=len(frames))


def partial(root, run, engine, case):
    """Exposing the new view one edge too early must not report a clean word."""
    source = case.source.replace("ram b: uint[257] depth 3 init COEFF", "ram b: uint[257] depth 3")
    (root/'cold.xdl').write_text(source)
    req = dict(version=1, top='cold.xdl', engine=engine, images=IMAGES, sim='filled')
    high, full = 1 << 256, (1 << 257) - 1
    blank = dict(prior=0, fresh=0, tap=0, refword=initial(512)[0], sampled=0)
    pins = dict(rst=0, take=0, update=1, slot=0, addr=0, data=high, mask=high)
    frames = [
        dict(inputs=dict(pins, rst=1), expect=blank),
        dict(inputs=pins, before=blank, expect=blank),
        dict(inputs=dict(pins, take=1, data=3, mask=full ^ high), before=blank,
             expect=dict(blank, prior=high + 5, fresh=high + 3, sampled=1)),
    ]
    (root/'filled').write_text(encode(frames))
    early = [frames[0], dict(inputs=dict(pins, take=1))]
    (root/'early').write_text(encode(early))
    queries = encode([req, dict(req, sim='early'), req]).encode()
    good, fault, retry = map(json.loads, run('--session-v1', data=queries, status=1).splitlines())
    require(good['ok'] and retry['ok'] and retry['plan_reused'], 'cold bank recovery')
    for reply in (good, retry):
        compare(reply['trace'], trace(frames, 'sim', engine))
    diag = fault['diagnostic']
    require(not fault['ok'] and diag['code'] == 'E_UNINITIALIZED' and
            diag['event'] == dict(kind='sample', index=2) and 'fresh' in diag['message'], diag)
    compare(fault['trace'], good['trace'][:1])


def check(exe, case, static, engines, replay):
    with TemporaryDirectory() as directory:
        root = Path(directory)
        name = case.top + '.xdl'
        (root/name).write_text(case.source)
        images = IMAGES if case.top == 'patch' else {}
        cmd = [name]
        for key, path in images.items():
            (root/path).write_bytes((HERE/path).read_bytes())
            cmd.extend(['--image', key + '=' + path])
        run = isolated_run(root, exe, runtime=()) if static else direct(root, exe)
        result = dict(events=len(case.rows))
        for engine in engines:
            frames = events(run, engine, cmd, case.rows)
            if case.top == 'patch':
                partial(root, run, engine, case)
                frames = list(samples(case.rows))
                require((HERE/"demo.jsonl").read_text() == encode(frames[:2]), "stale demo")
                actual = run(*cmd, '--engine', engine, '--sim', '-', data=encode(frames).encode())
                compare(list(map(json.loads, actual.splitlines())), trace(frames, 'sim', engine))
            result[engine] = session(root, run, engine, case, frames, images)
        if replay:
            result['cost'] = hardware(root, [exe, *cmd], case, None, {})
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--static-orc', action='store_true')
    parser.add_argument('--interpreter-only', action='store_true')
    parser.add_argument('--simulation-only', action='store_true')
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    engines = ['interpreter'] if args.interpreter_only else ['interpreter', 'orc']
    for top, inputs, outputs, vectors in [('patch', PATCH_INPUTS, PATCH_OUTPUTS, patch),
                                           ('snapshot', SNAP_INPUTS, dict(sample=512), snapshot)]:
        case = Case(top, top, (HERE/(top + '.xdl')).read_text(), inputs, outputs, {}, list(vectors()), {})
        print(top, check(exe, case, args.static_orc, engines, not args.simulation_only), flush=True)


if __name__ == '__main__':
    main()
