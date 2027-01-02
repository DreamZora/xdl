"""Use one Actions binary in a fresh namespace for each independent implementation."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdcarry.native import REVISION
from ..tdclock.mesh import inspector
from ..tdpins.compare import run
from .control import design, stimuli
from .selection import ALL, BOARDS, CONFIG

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("out", "kit", "divider", "training"):
        cli.add_argument("--"+field, type=Path, required=True)
    args = cli.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions build")
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    save_report(out/"revision.txt", REVISION+"\n")
    models = out/"model"
    models.mkdir()
    command = inspector()
    for name in ("build", "selection", "pads"):
        command.extend(["--ro-bind", HERE/(name+".py"), "/"+name+".py"])
    for file in ("device.toml", "base.json"):
        command.extend(["--ro-bind", (args.divider/file).resolve(strict=True), "/divider/"+file])
    prep = run([*command, "--ro-bind", (args.training/"model/fields.json").resolve(strict=True), "/fields.json",
                "--bind", models, "/model", "/usr/bin/python3", "-SB", "/build.py"], out/"prepare.log")
    require(prep.returncode == 0, "declaration")
    save_report(out/"inventory.json", prep.stdout)
    exe = (args.kit/"xumi").resolve(strict=True)
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    parts = out/"compiled"
    parts.mkdir()
    for part in sorted(models.iterdir()):
        work = parts/part.name
        work.mkdir()
        proc = run(["--bind", work, "/work", *tools, "--ro-bind", part/"device.toml", "/part/device.toml",
                    "/xumi", "device", "compile", "/part", "--out", "pack"], work/"compile.log")
        require(proc.returncode == 0, "compile "+part.name)

    events = {}
    for case, selected in (ALL | {"crossed": (), "inverted": ()}).items():
        work = out/"native"/case
        work.mkdir(parents=True)
        model = "control" if case in CONFIG else "default" if case == "restore" else case
        if case in BOARDS:
            source = HERE.parent/"tdcarry/divider.xum"
        else:
            source = work/"pad_cell.xum"
            text = design(selected)
            if case == "mixed":
                text = text.replace("in data:", "in key_n: bit @ctr, in data:")
            save_report(source, text)
        base = ["--bind", work, "/work", *tools, "--ro-bind", source, "/top.xum"]
        proc = run([*base, "--ro-bind", parts/model/"pack", "/part",
                    "--ro-bind", models/model/"pins.json", "/pins", "/xumi", "implement", "/top.xum",
                    "--device-data", "/part", "--pins", "/pins", "--seed", "1", "--out", "delivery"],
                   work/"implement.log")
        if case == "crossed":
            require(proc.returncode == 1 and "E_IMPLEMENT" in proc.stderr
                    and not (work/"delivery").exists(), "crossed data and enable")
            continue
        require(proc.returncode == 0 and json.loads(proc.stdout)["implementation"] == "native", case)
        if case in CONFIG:
            save_report(work/"events.jsonl", stimuli(selected))
            trial = run([*base, "/xumi", "/top.xum", "--events", "/work/events.jsonl"], work/"events.log")
            require(trial.returncode == 0, "events "+case)
            result = json.loads(trial.stdout.splitlines()[-1])
            require(result == dict(engine="interpreter", status="ok", checked=12, events=13), "event count")
            events[case] = result["checked"]
    save_report(out/"events.json", json.dumps(dict(events=events, crossed="E_IMPLEMENT"))+"\n")


if __name__ == "__main__":
    main()
