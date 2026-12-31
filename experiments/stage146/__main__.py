"""Host-side oracle for an isolated, natively executed feedback plan."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage141events.__main__ import sandbox
from experiments.stage78lang import require, word
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware
from .oracle import HERE, reference


def invoke(cmd, *args, code=0):
    proc = subprocess.run([*cmd, *args], capture_output=True, timeout=60)
    require(not proc.stderr and proc.returncode == code,
            (args, proc.returncode, proc.stderr[:400], proc.stdout[:400]))
    return proc.stdout


def exercise(root, cmd, engine):
    source = (HERE / 'dispatcher.xum').read_text()
    plan = (HERE / 'return.toml').read_text()
    dut = root / 'dispatcher.xum'
    script = root / 'return.toml'
    saved = root / 'report.json'
    dut.write_text(source)

    def run(*options, text=plan, code=0):
        script.write_text(text)
        raw = invoke(cmd, 'bench', dut.name, '--plan', script.name,
                     '--engine', engine, *options, code=code)
        return json.loads(raw)

    def exports():
        return [invoke(cmd, dut.name, '--emit', fmt) for fmt in ('sv', 'v', 'rtlil', 'gates')]

    def verify(result):
        rows = result['trace']
        require(result['engine'] == engine and result['steps'] == len(rows) == 155
                and result['status'] == 'sampled', result['status'])
        require(all(row['step'] == row['source_step'] == i for i, row in enumerate(rows, 1)),
                'trace index error')
        _, score, retired, bins = reference(rows)
        require(score['accepted'] > 3 and score['cancelled'] == 2 and score['pending'] == 0
                and score['accepted'] == score['delivered'] + 2 and retired[:2] == [34, 17], score)
        require(score == result['scores']['work'], result['scores'])
        require(bins == result['crosses']['turnaround'], result['crosses'])
        return rows

    original = exports()
    good = run()
    rows = verify(good)
    require(good['seed'] == 146 and run() == good, 'seed 146 did not repeat')
    varied = run(text=plan.replace('seed = 146', 'seed = 147'))
    require(varied['seed'] == 147 and verify(varied) != rows, 'seed 147 did not vary inputs')
    print(engine, good['scores'], good['crosses'])

    # Preserve requests but use FIFO ordering. Then restore arbitrary order
    # and flip the returned payload bit itself: the echoed ticket changes too.
    for corrupt in (False, True):
        observed = 35 if corrupt else 34
        if corrupt:
            dut.write_text(source.replace('done_b ? b :', 'done_b ? b ^ 1 :'))
        script_text = plan if corrupt else plan.replace('order = "any"', 'order = "fifo"')
        failed = run('--shrink', text=script_text, code=1)
        reduced = failed['reduced']
        for report in (failed, reduced):
            first = report['first']
            require(report['status'] == 'failed' and first['step'] == report['steps']
                    and first['score'] == 'work' and first['source_step'] == 12
                    and first['kind'] == 'mismatch' and first['accepted_at'] == 10
                    and first['expected'] == [17]
                    and first['actual'] == [observed], first)
            _, _, retired, _ = reference(report['trace'], corrupt=corrupt)
            require(retired == [observed], retired)
        retained = [r['source_step'] for r in reduced['trace']]
        require(failed['steps'] == 12 and reduced['steps'] == 4
                and retained == [1, 10, 11, 12], retained)
        saved.write_text(json.dumps(failed))
        replay = run('--replay', saved.name, text=script_text)
        require(replay == failed | {'reproduced': True}, replay)
        print(engine, observed, 'source 12 ->', reduced['steps'], 'retained', retained)
    # Replaying a genuine fault against a repaired circuit must not report
    # a reproduction. A result in the first idle phase is a separate fault.
    dut.write_text(source)
    stale = run('--replay', saved.name, code=2)
    require(stale['status'] == 'error' and 'reproduce' in stale['error'], stale)
    dut.write_text(source.replace('drive retired = drop', 'drive retired = !issue'))
    phantom = run(code=1)
    require(phantom['status'] == 'failed' and phantom['first']['kind'] == 'unexpected'
            and phantom['first']['step'] == 2, phantom['first'])

    # The first completed item now exposes a bit from uninitialized RAM.
    cold = source.replace('let take_a', 'ram ghost:uint[8] depth 1\n'
                          '        port uninit=read_now(ghost,0)\n        let take_a')
    cold = cold.replace('next used_a', 'write ghost(0,value,0)\n        next used_a')
    dut.write_text(cold.replace('drive reply = result', 'drive reply = complete ? uninit : result'))
    unknown = run(code=5)
    require(unknown['status'] == 'unknown' and unknown['first']['step'] == 11
            and unknown['first']['code'] == 'E_UNINITIALIZED'
            and unknown['trace'] == rows[:10], unknown['first'])
    dut.write_text(source)

    # An idle prefix is not evidence of a successful delivery, and an
    # accepted but unacknowledged item at the end cannot count as drained.
    checks = '[[score]]' + plan.split('[[score]]')[1]
    idle = plan.split('# The first job')[0] + checks
    empty = run(text=idle, code=3)
    require(empty['status'] == 'uncovered' and empty['scores']['work']['accepted'] == 0, empty)
    outstanding = plan.rsplit('[[phase]]', 1)[0] + checks
    pending = run(text=outstanding, code=3)
    require(pending['status'] == 'incomplete' and pending['scores']['work']['pending'] == 1,
            pending['scores'])
    # Invalid even if only the unselected arm overflows.
    bad = run(text=plan.replace('then=1,else=0', 'then=1,else=2', 1), code=2)
    require(bad['status'] == 'error' and 'does not fit' in bad['error'], bad)
    require(run() == good and exports() == original, 'restoration changed the run or hardware')
    return rows


def compare_hardware(compiler, root, trace):
    inputs = dict(clk=1, rst=1, flush=1, issue=1, lane=1, value=8, delay=2, ack=1, ticket=8)
    outputs = dict(ready=1, done=1, reply=8, retired=1)
    rows = []
    for sample in reference(trace)[0]:
        for clock, phase in enumerate(('before', 'after')):
            pins = sample[phase]
            expected = ({k: word(pins[k], w) for k, w in outputs.items()} if pins else
                        dict(ready='x', done='x', reply='x'*8, retired='0'))
            rows.append((dict(sample['inputs'], clk=clock), expected))
    source = root / 'dispatcher.xum'
    case = Case('feedback', 'dispatcher', source.read_text(), inputs, outputs, {}, rows, {})
    for fmt, language in [('v', '-g2005'), ('sv', '-g2012')]:
        design = invoke([compiler], source, '--emit', fmt)
        (root / 'design').write_bytes(design)
        subprocess.run(['iverilog', language, '-s', 'dispatcher', '-tnull', 'design'],
                       cwd=root, check=True, timeout=60)
    print(len(rows), 'observations per hardware path:', hardware(root, [compiler, source.name], case))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    parser.add_argument('--jit', action='store_true', help='also require native LLVM ORC')
    parser.add_argument('--hardware', action='store_true', help='replay RTL and both RTLIL views')
    args = parser.parse_args()
    with TemporaryDirectory() as path:
        root = Path(path)
        cmd = sandbox(args.compiler.resolve(strict=True), root)
        rows = exercise(root, cmd, 'interpreter')
        if args.jit:
            require(exercise(root, cmd, 'orc') == rows, 'different engine results')
        if args.hardware:
            compare_hardware(args.compiler.resolve(strict=True), root, rows)


if __name__ == '__main__':
    main()
