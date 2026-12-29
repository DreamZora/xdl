"""From repository root: snapshot one answer, compile it and run the public example."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import time

here = Path(__file__).resolve().parent
source, = here.glob("Trial.*")
tries = sorted(here.glob("try-*"))
if len(tries) >= 3 or any((p / "passed").exists() for p in tries):
    sys.exit("Already submitted")
out = here / f"try-{len(tries) + 1}"
out.mkdir()
shutil.copyfile(source, out / source.name)
os.environ.update(TOOLS=str(Path.cwd() / "target/stage94"),
                  XDL103=str(Path.cwd() / "target/stage103/transfer/xdl103"))
commands = [["sh", "build.sh", str(out)],
            ["iverilog", "-g2012", "-s", "smoke", "-o", str(out / "sim"),
             str(out / "Trial.sv"), "smoke.sv"],
            ["vvp", str(out / "sim")]]
history = []
with (out / "public.log").open("w") as log:
    for command in commands:
        start = time.time_ns()
        run = subprocess.run(command, cwd=here, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, timeout=90)
        history.append([command[0], start, time.time_ns(), run.returncode])
        (out / "timing.json").write_text(json.dumps(history) + "\n")
        log.write(run.stdout)
        print(run.stdout, end="")
        if run.returncode:
            sys.exit(run.returncode)
if "smoke OK" not in run.stdout:
    sys.exit("public replay incomplete")
(out / "passed").touch()
