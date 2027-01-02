"""Replay the combined control observations using the matching Actions executable."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdpins.compare import run
from .mesh import HERE, inspector
from .fanout import REVISION


def events(init):
    # Inputs are (clock, key_n, tick, D). The two release edges must both
    # hold the reset state; neither counts as a user sample.
    pulses = [(0,0,0,0), (1,0,0,0), (1,1,1,30), (0,1,1,31), (1,1,1,32),
              (0,1,1,33), (1,1,1,34), (0,1,1,35), (1,1,1,36),
              (0,1,0,37), (1,1,0,38), (1,0,0,39), (1,1,1,40),
              (0,1,1,41), (1,1,1,42), (0,1,1,43), (1,1,1,44),
              (0,1,0,45), (1,1,0,46), (0,1,1,47), (1,1,1,48),
              (0,1,1,49), (1,1,1,50)]
    expected = {8:(36,1), 9:(36,1), 10:(38,1), 18:(46,0), 19:(46,0), 20:(48,1), 21:(48,1), 22:(50,0)}
    for i, (clk, key, tick, data) in enumerate(pulses):
        d = dict(inputs=dict(clk=clk, key_n=key, tick=tick, d=data))
        if i:
            q, led = expected.get(i, (init, 0))
            d.update(expect=dict(q=q, led=led))
        yield json.dumps(d)+"\n"


def main():
    cli = ArgumentParser(description=__doc__)
    for option in ("production", "kit", "out"):
        cli.add_argument("--"+option, type=Path, required=True)
    args = cli.parse_args()
    require(all((root/"revision.txt").read_text().strip() == REVISION
                for root in (args.production, args.kit)), "revision mismatch")
    os.umask(0o077)
    root = args.out.resolve()
    root.mkdir()
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/tmp"]
    report = dict(revision=REVISION, replays={}, rejected=[])
    original = (HERE/"state.xum").read_text()
    for init in (0, 1, 4194305, 4194304):
        vector = root/f"{init}.jsonl"
        save_report(vector, "".join(events(init)))
        samples = {"good": original}
        if not init:
            target = "tick ? !lit : pad"
            samples.update({label: original.replace(target, source)
                            for label, source in (("pipeline", "lit"), ("no_enable", "!lit"),
                                                  ("same_polarity", "tick ? lit : pad"))})
            samples["async"] = original.replace("async_sync", "async")
        for tag, source in samples.items():
            text = root/f"{tag}-{init}.xum"
            save_report(text, source)
            trial = run([*tool, "--ro-bind", text, "/state.xum", "--ro-bind", vector, "/events",
                         "/xumi", "/state.xum", "-P", f"INIT={init}", "--events", "/events"],
                        root/f"{tag}-{init}.log")
            if tag != "good":
                require(trial.returncode == 1 and "mismatch" in trial.stderr.lower(), tag)
                report["rejected"].append(tag)
            else:
                last = json.loads(trial.stdout.splitlines()[-1])
                require(trial.returncode == 0 and last == dict(engine="interpreter", status="ok",
                                                              checked=22, events=23), str(init))
                report["replays"][str(init)] = last

    # Only the offline checker sees the measured device. No TD file or
    # private address is passed to the event simulator.
    folder = root/"mutants"
    folder.mkdir()
    model = (args.production/"model").resolve(strict=True)
    prep = run([*inspector(), "--ro-bind", model, "/model",
                "--ro-bind", HERE/"bad_controls.py", "/bad.py", "--bind", folder, "/mutants",
                "/usr/bin/python3", "-SB", "/bad.py"], root/"prepare.log")
    require(prep.returncode == 0, "control mutation")
    for case, reason in (("duplicate", "duplicate write to bit"),
                         ("shared", "no verified implementation"), ("restored", None)):
        output = root/case
        output.mkdir()
        device = model/"device.toml" if not reason else folder/(case+".toml")
        proc = run(["--ro-bind", exe, "/xumi", *libs([exe]), "--bind", output, "/work", "--chdir", "/work",
                    "--ro-bind", device, "/data/device.toml", "--ro-bind", model/"base.json", "/pins",
                    "--ro-bind", HERE/"state.xum", "/state.xum", "/xumi", "implement", "/state.xum",
                    "--device-data", "/data", "--pins", "/pins", "--seed", "1", "--out", "delivery"],
                   root/(case+".log"))
        if reason:
            require(proc.returncode == 1 and reason in proc.stderr and not (output/"delivery").exists(), case)
            report["rejected"].append(case)
    require(proc.returncode == 0, "recovery")
    audit = run([*inspector(), "--ro-bind", (args.production/"native/base/delivery").resolve(), "/old",
                 "--ro-bind", output/"delivery", "/new",
                 "/usr/bin/cmp", "/old/image.bit", "/new/image.bit"], root/"restore.log")
    require(audit.returncode == 0, "restoration")
    report["restored"] = True
    save_report(root/"report.json", json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
