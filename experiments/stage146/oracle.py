"""Model completion deadlines, never a pair of RTL decrementers."""
import json
from itertools import product
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage72 import require

HERE = Path(__file__).resolve().parent


def stimulus(source, prior, rng):
    issue, lane, value, delay = 0, 0, 0, 0
    if source in (10, 11, 14, 154):
        issue = 1
        lane, value, delay = {10: (0, 17, 3), 11: (1, 34, 0),
                              14: (1, 99, 3), 154: (0, 51, 2)}[source]
    if 16 <= source <= 143:
        issue, lane = rng.choice([0, 1, 1]), rng.randrange(2)
        value, delay = rng.randint(101, 249), rng.randrange(4)
    feedback = 12 <= source <= 14 or 16 <= source <= 153
    return dict(rst=int(source in (1, 155)), flush=int(source == 15), issue=issue, lane=lane,
                value=value, delay=delay, ack=prior['done'] if feedback else 0,
                ticket=prior['reply'] if feedback else 0)


def reference(trace=None, *, corrupt=False):
    jobs = {}
    retired = []
    accepted = cancelled = 0
    bins = {axis: [] for axis in product(range(2), repeat=2)}
    prior = None
    history = []
    rng = random.Random(146)
    for step, row in enumerate(trace if trace is not None else [{}] * 155, 1):
        source = row.get('source_step', step)
        pins = stimulus(source, prior, rng)
        if trace is not None:
            inputs = row['inputs']
            if 16 <= source <= 143:
                require(inputs['issue'] in (0, 1) and inputs['lane'] in (0, 1)
                        and 101 <= inputs['value'] <= 249 and 0 <= inputs['delay'] <= 3,
                        (step, 'constraint', inputs))
                for key in ('issue', 'lane', 'value', 'delay'):
                    pins[key] = inputs[key]
            require(inputs == pins, (step, 'drive', pins, inputs))

        # If both lanes can return now, lane 0 wins. A ticket must echo the
        # previous visible reply, not the request being offered in this step.
        def observe(time):
            ready = sorted(key for key, (_, due) in jobs.items() if due <= time)
            chosen = ready[0] if ready else None
            value = jobs[chosen][0] if ready else 0
            if corrupt and chosen == 1:
                value ^= 1
            take = bool(ready and pins['ack'] and pins['ticket'] == value and not pins['flush'])
            return chosen, dict(ready=int(pins['lane'] not in jobs), done=int(bool(ready)),
                                reply=value, retired=int(take))

        chosen, before = observe(step - 1)
        if not pins['rst']:
            bins[before['done'], pins['issue']].append(step)
        if pins['rst'] or pins['flush']:
            cancelled += len(jobs)
            jobs.clear()
        else:
            if before['retired']:
                retired.append(before['reply'])
                del jobs[chosen]
            if pins['issue'] and before['ready']:
                jobs[pins['lane']] = pins['value'], step + pins['delay']
                accepted += 1
        _, prior = observe(step)
        history.append(dict(inputs=pins, before=before if step > 1 else None, after=prior))
        if trace is not None:
            for phase, expected in history[-1].items():
                require(row.get(phase) == expected, (step, phase, row.get(phase), expected))
    score = dict(accepted=accepted, delivered=len(retired), cancelled=cancelled, pending=len(jobs))
    crosses = [dict(values=list(axis), hits=len(hits), first=hits[0] if hits else None)
               for axis, hits in bins.items()]
    return history, score, retired, crosses


def baseline(exe):
    history, score, retired, crosses = reference()
    require(retired[:2] == [34, 17] and score['cancelled'] == 2 and not score['pending'], score)
    rows = []
    for observation in history:
        row = dict(inputs=observation['inputs'], expect=observation['after'])
        if observation['before'] is not None:
            row['before'] = observation['before']
        rows.append(json.dumps(row) + '\n')
    data = ''.join(rows).encode()
    with TemporaryDirectory() as path:
        root = Path(path)
        (root / "dispatcher.xum").write_bytes((HERE / "dispatcher.xum").read_bytes())
        run = isolated_run(root, exe.resolve(strict=True), runtime=())
        compare_baseline(run, data, history, score, crosses)


def compare_baseline(run, data, history, score, crosses):
    for engine in ('interpreter', 'orc'):
        result = run('dispatcher.xum', '--sim', '-', '--engine', engine, data=data)
        *trace, end = map(json.loads, result.splitlines())
        require(end == dict(samples=155, checked=155, engine=engine, status='ok'), end)
        for n, (row, want) in enumerate(zip(trace, history, strict=True), 1):
            require(row == dict(sample=n, before=want['before'], after=want['after']), (n, row))
        print(engine, score, crosses)


if __name__ == '__main__':
    baseline(Path(sys.argv[1]))
