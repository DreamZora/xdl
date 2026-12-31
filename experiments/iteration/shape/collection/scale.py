from pathlib import Path
import subprocess
import time

here = Path.cwd()
root = here.parents[2]
number = len(list(here.glob('draft*'))) + 1
if (here/'done').exists() or number > 3:
    raise SystemExit('closed')
folder = here / f"draft{number}"
folder.mkdir()
(folder / 'scales.xum').write_bytes((here / 'scales.xum').read_bytes())
rule = 'direct' if here.name == 'scales-old' else 'origin'
proc = subprocess.run(['python3','-m','xumi_tools','wiring','check',
                       here.parent/'starters'/f'{rule}.json', folder/'scales.xum',
                       '--lib',here/'weigh.xum','--compiler','target/iteration-base'],
                      cwd=root,text=True,capture_output=True)
(folder / 'diagnostic').write_text(proc.stderr)
(folder / 'time').write_text(str(time.time_ns())+'\n')
print(proc.returncode, proc.stderr)
if proc.returncode==0:
    (here/'done').touch()
