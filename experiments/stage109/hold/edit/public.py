from pathlib import Path
from answer import monitor

cmd = ['target/iteration-base', Path(__file__).with_name('archive.xdl')]
for pairs, target in [
        ([(0, 0), (1, 0), (0, 0), (0, 1)], 'sampled'),
        ([(0, 0), (1, 0), (0, 0), (0, 0), (0, 0)], 'counterexample')]:
    inputs = [dict(rst=int(i == 0), record_in=a, busy=0, commit_in=w, retry=0)
              for i, (a, w) in enumerate(pairs)]
    result = monitor(cmd, inputs)
    assert result['status'] == target, result
    if target == 'counterexample':
        assert result['first']['sample'] == 5
print('ok')
