"""Run the pinned old tools and a package-only deployment in separate directories."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from .faults import exercise_faults
from .old_failure import old_files, reproduce
from .reference import (ADD, BASE, BRIDGE, HERE, NAME, PKG, PROJECT, ROOT, STATUS,
                        corners, digest, fingerprint, require, verify)

PACKAGE = "external package"
DRIVER = [sys.executable, "-E", "-S", "-m", "xumi_tools"]
TOOLS = [*DRIVER, "extensions", "--extension", PACKAGE, "--locked", "lock.json"]
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "XDL", "XUMI"))}
ENV.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")


def run(cwd, command, status=0, error=None, env=ENV):
    proc = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
    require(proc.returncode == status, (command, proc.returncode, proc.stdout[-200:], proc.stderr[-800:]))
    if error:
        require(error in proc.stderr and not proc.stdout, (error, proc.stderr))
    else:
        require(not proc.stderr, proc.stderr)
        return json.loads(proc.stdout) if proc.stdout else None


def install(base, exe):
    old, new = base/"before", base/"new checkout"
    old.mkdir()
    archive = subprocess.check_output(["git", "archive", BASE, "xdl_tools"], cwd=ROOT)
    subprocess.run(["tar", "-xf", "-"], cwd=old, input=archive, check=True)
    shutil.copytree(ROOT/"xumi_tools", new/"xumi_tools", ignore=shutil.ignore_patterns(
        "__pycache__", "timing", "clockpaths", "iceio", "iceproduct", "legacy.py"))
    # Do not deploy any target selection manifests to the new installation.
    for folder in (old, new):
        for src in [PROJECT/"PipeAdd.xum", PROJECT/"p1.xumt", PROJECT/"p10.xumt", PROJECT/"ports.xumt",
                    HERE.parent/"constraints/modes/peripheral.xumt", ROOT/"examples/clocks/level.xum",
                    *(HERE.parent/"stage24"/s for s in ("generated.xumt", "tight.xumt", "level.xumt",
                                                       "generated.toml", "level-async.toml", "unknown.toml"))]:
            shutil.copyfile(src, folder/src.name)
    for config in PROJECT.glob("*.toml"):
        shutil.copyfile(config, old/config.name)
    registered = tomllib.loads((PKG/"package.toml").read_text())["files"].values()
    for entry in ["package.toml", *registered]:
        dest = new/PACKAGE/entry
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PKG/entry, dest)
    run(new, [exe, "--extension", PACKAGE, "--emit", "extension-lock", "-o", "lock.json"])
    lock = json.loads((new/"lock.json").read_bytes())
    require(run(new, TOOLS) == lock and lock["roots"] == {NAME: NAME}, "lock disagreement")
    return old, new, lock


def command(name, exe, libs, old=False):
    if name in ADD:
        clock, ports = ADD[name]
        task = "timing"
        args = ["PipeAdd.xum", "--timing", clock+".xumt", "--timing", ports+".xumt"]
        if old:
            args.extend(["--target", "xumi.toml"])
    else:
        clock, relation = BRIDGE[name]
        task = "clockpaths"
        args = ["level.xum", "--timing", clock+".xumt", "--relation", relation+".toml"]
        for corner in corners(name):
            args.extend(["--corner", corner])
    tool = [*DRIVER, task] if old else [*TOOLS, "--run", NAME+":"+task, "--"]
    return [*tool, *args, "--compiler", exe, "--liberty", libs]


def checked(folder, name, command, lock=None):
    out = folder/name
    status = {"violated": 1, "unresolved": 3}.get(STATUS[name], 0)
    row = run(folder, [*command, "--out", name], status=status)
    report = json.loads((out/"report.json").read_bytes())
    require(row["status"] == report["status"] and set(row["views"]) == set(corners(name)), row)
    if lock:
        scoped = json.loads(json.dumps(lock))
        scoped["packages"][NAME]["path"] = "."
        require(report.pop("extension") == scoped, "report does not cover package")
    # Check every delivered byte before comparing only the invariant content.
    files = report["artifacts"]
    for file, checksum in files.items():
        require(digest(out/file) == checksum, file)
    for corner, view in report["views"].items():
        token = view.pop("token")
        for suffix in (".tcl", ".log"):
            file = corner+suffix
            data = (out/file).read_bytes()
            require(token.encode() in data, file)
            if lock:
                # New precision evidence is independently checked by the adapter.
                # Compare every line available to the earlier tool.
                extra = [s for s in data.splitlines(keepends=True)
                         if s.startswith((b"PATH_SECONDS ", b'            puts "PATH_SECONDS '))]
                require(len(extra) == (1 if suffix == ".tcl" else view["observed"]), file)
                data = b"".join(s for s in data.splitlines(keepends=True) if s not in extra)
            files[file] = sha256(data.replace(token.encode(), b"TOKEN")).hexdigest()
    if name in ADD:
        target = report.pop("target")
        report["target_config"] = {role: target["packages"][key]["config"]
                                   for role, key in target["selected"].items()}
    return report, verify(name, report)


def exercise(base, exe, libs):
    old, new, lock = install(base, exe)
    cases, tools, models = {}, {}, {}
    for name in STATUS:
        before = command(name, exe, libs, old=True)
        if name == "divide":
            rejection = reproduce(old, exe, libs, run, before)
        else:
            baseline, previous = checked(old, name, before)
        report, views = checked(new, name, command(name, exe, libs), lock)
        if name == "divide":
            rejection["logs_without_tokens"] = old_files(old, report)
        else:
            require(report == baseline and views == previous, (name, "changed fields",
                    [k for k in report.keys() | baseline.keys() if report.get(k) != baseline.get(k)]))
        if not tools:
            tools.update(report["tools"])
            models.update(report["liberty"])
        require(tools == report["tools"] and report["liberty"].items() <= models.items(), name)
        del report["tools"]  # Recorded and compared once across both installs and all reports.
        cases[name] = dict(status=report["status"], views=views, mapped=digest(new/name/"mapped.v"),
                           constraints=digest(new/name/"design.sdc"), normalized=fingerprint(report))
        print(name, cases[name]["status"], sum(v["observed"] for v in views.values()), flush=True)
    errors, empty = exercise_faults(new, exe, libs, command, run, ENV, TOOLS, lock, PACKAGE)
    require(digest(exe) == tools["xumi"]["sha256"], "compiler changed")
    return dict(baseline=BASE, tools=tools, models=models, lock=lock, cases=cases,
                old_error=rejection, errors=errors, empty_replay=empty)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--liberty", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = args.out or Path(tmp)/"run"
        work.mkdir(parents=True)
        result = exercise(work.resolve(), args.compiler.resolve(strict=True), args.liberty.resolve(strict=True))
        (work/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
        if args.compare:
            previous = json.loads((HERE/"results.json").read_bytes())
            actual = result["tools"]["xumi"]["sha256"]
            if previous["tools"]["xumi"]["sha256"] != actual:
                print("Both deployments used rebuilt xumi", actual)
                previous["tools"]["xumi"]["sha256"] = actual
            require(result == previous, "archive changed")


if __name__ == "__main__":
    main()
