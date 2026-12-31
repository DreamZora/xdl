"""Rebuild F74 and check every before/after observation, without DUT-derived expectations."""
import argparse
import json
from pathlib import Path
from random import Random
import subprocess

HERE = Path(__file__).resolve().parent


def vectors(n):
    width = n * 8
    full = (1 << width) - 1
    lanes = (1 << n) - 1
    rng = Random(143)
    q = carry = 0
    for i in range(400):
        a, b, mask = rng.getrandbits(width), rng.getrandbits(width), rng.getrandbits(n)
        if i < 4:
            a, b, mask = [(full, 1, lanes), (0, full, lanes), (full, 1, 0),
                          (full, 1, (1 << (n - 1)) | 1)][i]
        if 5 <= i < n + 5:
            mask = 1 << (i - 5)
        rst, take = int(i % 83 == 0), int(i % 7 != 4)
        row = dict(inputs=dict(a=a, b=b, mask=mask, rst=rst, take=take))
        if i:
            row['before'] = dict(q=q, carry=carry)
        if rst:
            q = carry = 0
        elif take:
            carry, total = divmod(a + b, full + 1)
            old, new = q.to_bytes(n, 'little'), total.to_bytes(n, 'little')
            q = int.from_bytes(bytes(new[j] if mask >> j & 1 else old[j]
                                     for j in range(n)), 'little')
        yield dict(row, expect=dict(q=q, carry=carry))


def run(exe, path, n, engine):
    flags = [str(exe), str(path), '-P', f'N={n}']
    data = ''.join(json.dumps(v) + '\n' for v in vectors(n))
    result = subprocess.run([*flags, '--sim', '-', '--engine', engine], input=data,
                            text=True, capture_output=True, timeout=60, check=True)
    trace = [json.loads(line) for line in result.stdout.splitlines()]
    if trace.pop() != dict(engine=engine, status='ok', samples=400, checked=400):
        raise ValueError('incomplete trace')
    for step, (got, ref) in enumerate(zip(trace, vectors(n), strict=True), 1):
        if got.get('before') != ref.get('before') or got['after'] != ref['expect']:
            raise ValueError((n, engine, step, got, ref))
    sv = subprocess.check_output([*flags, '--emit', 'sv'], text=True)
    print(n, engine, len(trace), sv.count('wire [' + str(8 * n - 1) + ':0] row$gen$'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--source', type=Path, default=HERE / 'Trial.xum')
    args = parser.parse_args()
    for count in (16, 64, 65):
        for mode in ('interpreter', 'orc'):
            run(args.compiler, args.source, count, mode)
