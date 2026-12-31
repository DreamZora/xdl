import json
from pathlib import Path
import subprocess
import time

here = Path.cwd()
number = len(list(here.glob('draft*'))) + 1
if (here/'done').exists() or number > 3:
    raise SystemExit('closed')
prefix, mode = here.name.split('-')
folder = here / f"draft{number}"
folder.mkdir()
file = prefix + '.xum'
(folder / file).write_bytes((here / file).read_bytes())
cmd = ['../../iteration-base', file]
if mode == 'new' and prefix == 'bins':
    cmd.extend(['--lib', '../../../experiments/stage105/pick_2d.xum', '--library-root', '../../../stdlib'])
if prefix == 'scales':
    cmd.extend(['--lib','weigh.xum'])
run = subprocess.run([*cmd, '--emit', 'sv'], capture_output=True, text=True)
t = time.time_ns()
(folder / 'diagnostic').write_text(run.stderr)
(folder / 'time').write_text(str(t)+'\n')
print(run.returncode, run.stderr)
if not run.returncode:
    (here / 'done').touch()
