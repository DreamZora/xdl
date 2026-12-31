"""Negative cases are run only on copies and on a temporary instrumented STA command."""
import json
from pathlib import Path
import shutil
import sys

from .reference import FAST, TYP, digest, require, verify


def missed_path(root, run, env, command, report):
    # Cut one real arithmetic association after the adapter has emitted SDC.
    # The external process must exit successfully. The adapter must reject it.
    aliases = json.loads(report.read_bytes())["resources"]["aliases"]
    cells = {row[0]["signal"]: cell for cell, row in aliases.items()}
    cut = (f"set_false_path -from [get_cells {cells['PipeAdd.left[0]']}] "
           f"-to [get_pins {cells['PipeAdd.total[4]']}/D]\n")
    directory = root/"bin"
    directory.mkdir()
    sta = directory/"sta"
    result = root/"exit.json"
    sta.write_text(f'''#!{sys.executable}
import json
from pathlib import Path
import subprocess
import sys
args = sys.argv[1:]
if "-version" not in args:
    with Path("design.sdc").open("a") as stream:
        stream.write({cut!r})
p = subprocess.run([{shutil.which("sta")!r}, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
if "-version" not in args:
    Path({str(result)!r}).write_text(json.dumps(dict(exit=p.returncode, missing=p.stdout.count(b"MISSING"))))
sys.stdout.buffer.write(p.stdout)
sys.exit(p.returncode)
''')
    sta.chmod(0o700)
    run(root, [*command, "--corner", TYP, "--out", "cut"], status=2, error="E_COVERAGE",
        env=dict(env, PATH=f"{directory}:{env['PATH']}"))
    evidence = json.loads(result.read_text())
    require(evidence == {"exit": 0, "missing": 2} and not (root/"cut").exists(), evidence)
    return evidence


def from_empty(root, exe, libs, command, run, env, package):
    cwd = root/"empty"
    cwd.mkdir()
    isolated = dict(env, PYTHONPATH=str(root))
    driver = [sys.executable, "-S", "-m", "xumi_tools", "extensions", "--extension"]
    run(cwd, [*driver, "."], status=2, error="missing manifest", env=isolated)
    run(cwd, [*driver, root/package, "--locked", root/"lock.json"], status=2,
        error="changed extension lock", env=isolated)
    # Locks are relative to the invoking directory. Preserve the original too.
    lock = root/"empty.lock"
    run(cwd, [exe, "--extension", root/package, "--emit", "extension-lock", "-o", lock])
    observed = {}
    for case in ("control", "divide"):
        original = command(case, exe, libs)
        args = [root/v if str(v).endswith((".xum", ".xumt", ".toml")) else v
                for v in original[original.index("--run"):]]
        invocation = [*driver, root/package, "--locked", lock, *args]
        out = root/("absolute-"+case)
        run(cwd, [*invocation, "--out", out], env=isolated)
        replay = run(cwd, [*invocation, "--verify-report", out/"report.json"], env=isolated)
        report = json.loads((out/"report.json").read_bytes())
        views = verify(case, report)
        observed[case] = sum(v["observed"] for v in views.values())
        require(replay["status"] == report["status"], case)
        for file in ("mapped.v", "design.sdc"):
            require(digest(out/file) == digest(root/case/file), file)
    require(not list(cwd.iterdir()), "empty working directory polluted")
    return observed


def exercise_faults(root, exe, libs, command, run, env, tools, lock, package):
    # Remove the first installation's path, then rebuild the already delivered reports.
    moved = root.rename(root.parent/"新位置")
    require(run(moved, tools) == lock, "relocated lock")
    report = Path("control/report.json")
    for name in ("control", "divide"):
        row = run(moved, [*command(name, exe, libs), "--verify-report", name+"/report.json"])
        require(row["status"] == ("met" if name == "control" else "checked"), "changed delivery")
    checks = {}

    def reject(name, args, code, status=2):
        run(moved, args, status=status, error=code)
        require(not (moved/"bad").exists(), "error produced an output")
        checks[name] = code

    def model(corner):
        return f"sg13g2_stdcell_{corner}.lib"

    models = moved/"models"
    models.mkdir()
    shutil.copyfile(libs/model(TYP), models/model(TYP))
    probe = [*command("control", exe, models), "--corner", FAST, "--out", "bad"]
    reject("missing_corner", probe, "E_MODEL")
    shutil.copyfile(libs/model(TYP), models/model(FAST))
    reject("wrong_corner", probe, "E_CORNER")
    # Preserve all three filenames and PVT labels. Change one library byte only.
    for file in libs.glob("sg13g2_stdcell_*.lib"):
        shutil.copyfile(file, models/file.name)
    with (models/model(TYP)).open("ab") as stream:
        stream.write(b"\n")
    reject("changed_model", [*command("divide", exe, models), "--out", "bad"], "E_MODEL")
    path = moved/package/"engine/clockpaths/check.tcl"
    data = path.read_bytes()
    path.write_bytes(data+b"\n")
    # Even unused clockpaths input invalidates the timing task.
    reject("changed_package", [*command("control", exe, libs), "--out", "bad"], "changed extension lock")
    reject("changed_native", [exe, "--extension", package, "--emit", "extension-lock",
                              "--extension-lock", "lock.json"], "E_LOCK", status=1)
    path.write_bytes(data)
    require(run(moved, tools) == lock, "package not restored")
    reject("stale_constraint", [*command("speed", exe, libs), "--verify-report", report], "E_STALE_REPORT")
    log = moved/"divide"/f"{TYP}.log"
    data = log.read_bytes()
    log.write_bytes(data[:-24])
    check = [*command("divide", exe, libs), "--verify-report", "divide/report.json"]
    reject("truncated_clock_log", check, "E_STALE")
    log.write_bytes(data)
    require(run(moved, check)["status"] == "checked", "clock report not restored")
    checks["path_cut"] = missed_path(moved, run, env, command("control", exe, libs), moved/report)
    return checks, from_empty(moved, exe, libs, command, run, env, package)
