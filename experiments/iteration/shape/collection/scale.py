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
(folder / 'scales.xdl').write_bytes((here / 'scales.xdl').read_bytes())
rule = 'direct' if here.name == 'scales-old' else 'origin'
proc = subprocess.run(['python3','-m','xdl_tools','wiring','check',
                       here.parent/'starters'/f'{rule}.json', folder/'scales.xdl',
                       '--lib',here/'weigh.xdl','--compiler','target/iteration-base'],
                      cwd=root,text=True,capture_output=True)
(folder / 'diagnostic').write_text(proc.stderr)
(folder / 'time').write_text(str(time.time_ns())+'\n')
print(proc.returncode, proc.stderr)
if proc.returncode==0:
    (here/'done').touch()
