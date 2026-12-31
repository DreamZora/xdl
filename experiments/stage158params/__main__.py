"""Exercise the same typed overrides in an isolated single-executable environment."""
import argparse
import json
from pathlib import Path
from shutil import copy
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import encode, run

HERE = Path(__file__).resolve().parent


def check(exe, work):
    for name in ('count.xum', 'd.jsonl', 'identity.jsonl', 'input.jsonl', 'xumi.toml'):
        copy(HERE / name, work)
    cmd = sandbox(exe, work)
    kinds = dict(N='nat', INVERT='bool')
    requests = []
    for count, invert in [(0, False), (0, True), (3, False), (3, True)]:
        params = dict(N=count, INVERT=invert)
        rows = [dict(inputs=dict(d=d), expect=dict(q=((d+count) % 256) ^ (255 if invert else 0)))
                for d in range(256)]
        output = run(work, [*cmd, 'count.xum', '-P', f'N={count}', '-P',
                            f'INVERT={str(invert).lower()}', '--sim', '-'], encode(rows))
        require(output[-1]['checked'] == 256, output[-1])
        requests.append(dict(params=params, emit='signature'))
    bad = dict(params=dict(INVERT=1))
    answers = run(work, [*cmd, 'count.xum', '--session'],
                  encode([*requests, bad, requests[0]]), 1)
    require('E_PARAM' in answers[-2]['error'], answers[-2])
    for request, response in zip(requests + requests[:1], answers[:-2] + answers[-1:], strict=True):
        signature = response['signature']
        require(signature['parameter_types'] == kinds, signature)
        require(json.dumps(signature['parameters'], sort_keys=True) ==
                json.dumps(request['params'], sort_keys=True), signature)

    def edit(enabled):
        return dict(version=1, top='count.xum', params=dict(N=0, INVERT=enabled),
                    sim='d.jsonl', edit_history=True, emit=['map', 'netmap', 'v', 'sv', 'rtlil', 'gates'])

    a, b, failure, restored = run(work, [*cmd, '--session-v1'],
                                   encode([edit(False), edit(True), edit(1), edit(False)]), 1)
    require(a['trace'][0]['after']['q'] == 17 and b['trace'][0]['after']['q'] == 238, b)
    require(failure['diagnostic']['code'] == 'E_PARAM', failure)
    require(restored['edit']['plan'] == 'undo' and a['artifacts'] == restored['artifacts'], restored)

    manifest = work / 'xumi.toml'
    text = manifest.read_text()
    matrix = [*cmd, 'project', 'xumi.toml', '--matrix']
    initial = json.loads(subprocess.check_output(matrix, timeout=60))
    for name, samples, ops in [('identity', 3, 0), ('inverted', 4, 4), ('restored', 3, 0)]:
        cfg = initial['configs'][name]
        unit = cfg['units']['@root']
        require(unit['signature']['parameter_types'] == kinds, unit)
        require(unit['traces']['bytes']['checked'] == samples, unit)
        require(cfg['comparison']['new']['metrics']['logic_ops'] == ops, cfg)
    manifest.write_text(text.replace('INVERT = true', 'INVERT = 1'))
    process = subprocess.run(matrix, capture_output=True, timeout=60)
    require(process.returncode == 1 and not process.stdout, process)
    error = json.loads(process.stderr)
    require(error['code'] == 'E_PARAM' and error['config'] == 'inverted', error)
    manifest.write_text(text)
    require(json.loads(subprocess.check_output(matrix, timeout=60)) == initial, 'stale matrix')
    print('1,024 checked inputs, both sessions and three configurations; rejection and undo passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    with TemporaryDirectory() as temp:
        check(parser.parse_args().compiler.resolve(strict=True), Path(temp))
