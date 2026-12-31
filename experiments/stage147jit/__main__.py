"""Change files underneath one isolated process; every trace has an independent oracle."""
import argparse
import json
import os
from pathlib import Path
from shutil import copyfile
import signal
import subprocess
from tempfile import TemporaryDirectory

from ..iteration.standalone import isolated_run
from ..stage72 import require
from ..stage141hold.__main__ import compare, encode, trace
from ..stage143memory.__main__ import values
from ..stage143memory.oracle import snapshot
from ..stage144.baseline import vectors

HERE = Path(__file__).resolve().parent.parent


def failure(reply, code, prefix, position):
    require(not reply['ok'] and reply['diagnostic']['code'] == code, reply.get('diagnostic'))
    compare(reply['trace'], prefix)
    event = reply['diagnostic']['event']
    require(event['index'] == position, event)
    return event


def replace(path, text):
    # Same inode, optionally the same size, and always the same mtime.
    path.write_text(text)
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))


def check_success(reply, expected, reuse):
    require(reply['ok'] and reply['plan_reused'] == reuse, reply.get('diagnostic', reuse))
    compare(reply['trace'], expected)


def masked(root, send):
    path = root / 'rows'
    source = root / 'Trial.xum'
    original = (HERE / 'stage144' / source.name).read_text()
    source.write_text(original)
    rows = list(vectors(64))
    expect = trace(rows, 'sim', 'orc')
    request = dict(top='Trial.xum', sim=path.name)
    replace(path, encode(rows))
    check_success(send(request), expect, False)
    check_success(send(request, stream_trace=True), expect, True)

    # Flip only the expected carry in the second batch. The following
    # bad line must not hide the earlier mismatch, even in live replies.
    bad = json.loads(json.dumps(rows))
    bad[36]['expect']['carry'] ^= 1
    require(len(encode(bad)) == len(encode(rows)), 'length drift')
    for broken in (encode(bad), encode(bad[:37]) + '{\n'):
        replace(path, broken)
        failure_reply = send(request, stream_trace=True, capture=True)
        event = failure(failure_reply, 'E_MISMATCH', expect[:36], 37)
        require((event['signal'], event['phase'], event['actual']) ==
                ('carry', 'after', rows[36]['expect']['carry']), event)
        (root / 'fault.json').write_text(json.dumps(failure_reply['bundle']))

    changed = json.loads(json.dumps(rows))
    changed[1]['inputs']['a'] = 1 << 511
    replace(path, encode(changed))
    event = failure(send(request), 'E_MISMATCH', expect[:1], 2)
    require(event['signal'] == 'q' and event['actual'] == (1 << 511) - 1, event)
    replace(path, encode(rows))
    check_success(send(request), expect, True)
    failure(send(request, params=dict(N=63)), 'E_VECTOR', [], 1)
    check_success(send(request), expect, False)
    source.write_text(original.replace('take ? bit_at(sum, W) : overflow', '0'))
    event = failure(send(request), 'E_MISMATCH', expect[:2], 3)
    require((event['signal'], event['actual'], event['expected']) == ('carry', 0, 1), event)
    source.write_text(original)
    check_success(send(request), expect, False)
    check_success(send(request), expect, True)
    print('F74: 400 samples; changed expectation 37, input 2, width 1, source 3; recovered')


def dual(root, send):
    copyfile(HERE / 'stage143memory/snapshot.xum', root / 'snapshot.xum')
    path = root / 'rows'
    request = dict(top='snapshot.xum', events=path.name)
    rows = [dict(inputs=pins, expect=values(bits)) for pins, bits in snapshot()]
    expect = trace(rows, 'events', 'orc')
    replace(path, encode(rows))
    check_success(send(request), expect, False)
    check_success(send(request, stream_trace=True), expect, True)
    broken = json.loads(json.dumps(rows[:4]))
    for row in broken[2:]:
        row['inputs']['mask'] = 1 << 511
    replace(path, encode(broken) + '{\n')
    failure(send(request), 'E_RAM_COLLISION', expect[:3], 4)
    replace(path, encode(rows))
    check_success(send(request), expect, True)
    print('RAM: 220 events with unknowns; collision 4; recovered')


def edits(root, send):
    # A leaf consumes an image and its parent exposes a single output pin.
    (root / 'top.xum').write_text('''module top(in clk:clock,in r:bit,in a:uint[1],out y:uint[8]){
      sync rising(clk) reset high(r) {
        inst u=leaf(clk=clk,r=r,a=a)
        drive y=u.y
      }
    }''')
    leaf = '''module leaf(in clk:clock,in r:bit,in a:uint[1],out y:uint[8]){
      sync rising(clk) reset high(r) {
        rom data:uint[8] depth 2 init DOC
        port q=read_now(data,a)
        drive y=q +% 1
      }
    }'''
    source = root / 'leaf.xum'
    image = root / 'image'
    request = dict(top='top.xum', libs=[source.name], sim='rows', images={'DOC': image.name})
    rows = [dict(inputs=dict(r=1-i, a=i)) for i in range(2)]
    (root / 'rows').write_text(encode(rows))
    for first, sign, hit in [(1, '+', False), (1, '+', True), (7, '+', False),
                             (7, '-', False), (7, '-', True), (1, '+', False)]:
        replace(image, f'{first:02x}\n08\n')
        replace(source, leaf.replace('+%', sign+'%'))
        inc = 1 if sign == '+' else -1
        expected = [dict(sample=1, before=None, after=dict(y=first+inc)),
                    dict(sample=2, before=dict(y=8+inc), after=dict(y=8+inc)),
                    dict(engine='orc', samples=2, checked=0, status='ok')]
        check_success(send(request), expected, hit)
    print('ROM: leaf and image edits, fresh reset, full rollback')


def verify(root, exe):
    command = ['bwrap', '--die-with-parent', '--unshare-all', '--clearenv',
               '--ro-bind', exe, '/xumi', '--ro-bind', root, '/project',
               '--chdir', '/project', '/xumi', '--session-v1']
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as proc:
        def send(req, **options):
            print(json.dumps(dict(version=1, engine='orc') | req | options),
                  file=proc.stdin, flush=True)
            line = proc.stdout.readline()
            require(bool(line), 'session ended before a complete response')
            return json.loads(line)

        masked(root, send)
        dual(root, send)
        edits(root, send)
        out, err = proc.communicate(timeout=5)
        require(proc.returncode == 1 and not out and not err, (proc.returncode, out, err))

    # Original stimulus has been replaced several times. Replay from the
    # bundle only; the mutable V1 cache must not be necessary here.
    offline = isolated_run(root, exe, runtime=())
    report = json.loads(offline('--replay-bundle', 'fault.json'))
    require(report['reproduced'] and report['diagnostic']['event']['index'] == 37, report)
    print('capture: replayed first difference from frozen rows')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('static_orc', type=Path)
    args = parser.parse_args()
    signal.alarm(90)
    with TemporaryDirectory() as work:
        verify(Path(work), args.static_orc.resolve(strict=True))
