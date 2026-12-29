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
captured = list(here.glob("filters*.xdl*"))
for file in captured:
    (folder / file.name).write_bytes(file.read_bytes())
log = []
passed = True
for layout in ("Tag", "Event"):
    source = f"filters_{layout.lower()}.xdl"
    if here.name == "filters-new":
        proc = subprocess.run(["python3","-m","experiments.stage107.bind",str(here / 'filters.xdl.in'),layout],
                              cwd=root,text=True,capture_output=True)
        log.append(proc.stderr)
        if proc.returncode:
            passed = False
            continue
        (folder / source).write_text(proc.stdout)
    proc = subprocess.run([root / "target/iteration-base", source, "--emit","sv"],
                          cwd=folder,text=True,capture_output=True)
    log.append(proc.stderr)
    if proc.returncode:
        passed = False
(folder / 'time').write_text(str(time.time_ns())+'\n')
(folder / 'diagnostic').write_text(''.join(log))
print("OK" if passed else "FAIL", ''.join(log))
if passed:
    (here / 'done').touch()
