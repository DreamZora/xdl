"""Offline divider edit screen; the only producer inside the box is xumi."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter_ns as now

from ....evidence import read_bytes
from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ....stage193.__main__ import reply
from ...td.__main__ import BOX
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..connected.__main__ import REVISION
from ..joint import CASES, mount

HERE = Path(__file__).resolve().parent
CANDIDATE = "fdd897e9640851e0a6b6b2e61c6330ffe0112ad9b990415b50c64179049f8c68"
BASE = "f0760fcf3007ba78dfcaf47dcdbf644de95f293a4e67703d1a7c11c47026a795"


def design(case, dest):
    key, init, pins, _ = CASES[case]
    return ["/divider.xum", "--pins", "/"+pins+".json", "-P", f"KEY={key}", "-P", f"INIT={init}",
            "--seed", "1", "--out", dest]


def produce(out, carry, kit, revision):
    exe = kit/"xumi"
    device = carry/"connected-16/data"
    setup = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    command = [*setup, "--bind", out, "/work", "--ro-bind", device/"device.toml", "/device/device.toml",
               "/xumi", "device", "compile", "/device", "--out", "pack"]
    started = now()
    build = run(command, out/"compile.log")
    compile_ns = now() - started
    require(build.returncode == 0, "compile")
    mount(setup, out/"pack", "part")
    mount(setup, HERE.parent/"pins_only/divider.xum", "divider.xum")
    for pins in ("base", "restore", "all", "cut"):
        mount(setup, device/(pins+".json"), pins+".json")
    rows = []

    def record(label, case, start, response):
        elapsed = now() - start
        if response:
            save_report(out/(label+".json"), response.decode())
        rows.append(dict(label=label, case=case, wall_ns=elapsed))

    def single(label, case, checkpoint=None, damaged=False):
        folder = out/label
        folder.mkdir()
        cmd = [*BOX, *setup, "--bind", folder, "/work"]
        args = design(case, "delivery")
        if checkpoint:
            mount(cmd, checkpoint, "moved.json")
            args.extend(["--resume", "/moved.json"])
        cmd.extend(["/xumi", "implement", *args, "--device-data", "/part"])
        start = now()
        sample = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                                env={"PATH":"/usr/bin:/bin"})
        record(label, case, start, sample.stdout)
        save_report(folder/"stderr.log", sample.stderr.decode())
        if damaged:
            require(sample.returncode == 1 and b"checkpoint" in sample.stderr.lower()
                    and not (folder/"delivery").exists(), "corrupt checkpoint")
        else:
            require(sample.returncode == 0 and json.loads(sample.stdout)["status"] == "ok", label)

    for name in CASES:
        single("full-"+name, name)
    work = out/"session"
    work.mkdir()
    command = [*BOX, *setup, "--bind", work, "/work",
               "/xumi", "implement", "--session", "--device-data", "/part"]

    with (out/"session.log").open("xb") as log:
        opened = now()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=log, bufsize=0, env={"PATH":"/usr/bin:/bin"}) as proc:
            def request(label, case, failure=False):
                args = design(case, "restore" if label == "occupied" else label)
                if label == "save":
                    args.append("--checkpoint")
                if label == "cut":
                    args[2] = "/cut.json"
                if label == "invalid":
                    args[4] = "KEY=4"
                line = (json.dumps(args)+"\n").encode()
                start = opened if label == "base" else now()
                proc.stdin.write(line)
                response = reply(proc, start)
                record(label, case, start, response)
                status = json.loads(response)
                if failure:
                    require(status["status"] == "failed" and status["error"]
                            and not (work/label).exists(), label)
                else:
                    require(status["status"] == "ok", label)

            try:
                request("base", "base")
                request("repeat", "base")
                for case in list(CASES)[1:]:
                    request(case, case)
                request("invalid", "base", True)
                request("cut", "base", True)
                request("occupied", "both", True)
                request("retry", "base")
                request("save", "base")
                stop = now()
                proc.stdin.close()
                require(proc.wait(timeout=180) == 0, "session exit")
                close_ns = now() - stop
            except BaseException:
                proc.kill()
                raise

    saved = work/"save/checkpoint.json"
    single("resume-same", "base", saved)
    single("resume", "zero", saved)
    # A real truncated checkpoint, isolated from the valid published file.
    bad = out/"truncated.json"
    damage = run([*inspector(), "--ro-bind", saved, "/saved", "--bind", out, "/out",
                  "/usr/bin/python3", "-SB", "-c",
                  "s=open('/saved','rb').read(); open('/out/truncated.json','xb').write(s[:len(s)//2])"],
                 out/"damage.log")
    require(damage.returncode == 0, "damage control")
    single("damaged", "zero", bad, True)
    single("recover", "zero")
    save_report(out/"samples.json", json.dumps(dict(revision=revision, compile_ns=compile_ns,
                close_ns=close_ns, checkpoint_bytes=saved.stat().st_size, samples=rows), indent=2))


def inspect(out, carry, results, candidate):
    cmd = inspector()
    mount(cmd, HERE/"audit.py", "audit.py")
    mount(cmd, HERE.parent/"whole/check.py", "whole.py")
    mount(cmd, HERE.parent/"connected/worker.py", "worker.py")
    mount(cmd, HERE.parent/"connected/boundary.py", "boundary.py")
    mount(cmd, HERE.parent/"pins_only/prepare.py", "prepare.py")
    mount(cmd, HERE.parents[1]/"tdpads/selection.py", "literal.py")
    mount(cmd, carry/"transport-inv-train-2/data/fields.json", "fixed.json")
    mount(cmd, carry/"transport-policies-2/fields.json", "unused.json")
    mount(cmd, carry.parent/"tdpads/activation-1/data/extra.json", "output.json")
    mount(cmd, carry/"connected-16", "verified")
    mount(cmd, carry/"join-td-1", "td")
    mount(cmd, carry/"join-plans-2/inputs", "reference")
    if candidate:
        baseline = read_bytes(BASE, "experiments/stage197/tdcarry/edits/evidence/79653ced/report.json")
        save_report(results/"baseline.json", baseline.decode())
        mount(cmd, results/"baseline.json", "baseline.json")
    mount(cmd, out, "run")
    start = now()
    result = run([*cmd, "/usr/bin/python3", "-SB", "/audit.py"], results/"audit.log")
    elapsed = now() - start
    require(result.returncode == 0, "audit")
    report = json.loads(result.stdout)
    report["batch_verification_ns"] = elapsed
    save_report(results/"report.json", json.dumps(report, indent=2)+"\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--archive", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--candidate-kit", type=Path, help="Actions kit for the fixed-cut rebind revision")
    args = cli.parse_args()
    archive, out = args.archive.resolve(strict=True), args.out.resolve()
    carry, kit = archive/"tdcarry", archive/"eg4-53313691404"
    revision = REVISION
    if args.candidate_kit:
        kit = args.candidate_kit.resolve(strict=True)
        require(kit.parent == archive, "private kit")
        revision = CANDIDATE
    require(out.parent == carry and out.name.startswith("connected-edits-"), "private destination")
    require((kit/"revision.txt").read_text().strip() == revision, "Actions revision")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    with (archive/".td-session.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out.mkdir()
        produce(out, carry, kit, revision)
        inspect(out, carry, out, revision == CANDIDATE)


if __name__ == "__main__":
    main()
