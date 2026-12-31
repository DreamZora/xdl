"""Exercise a supplied compiler, standard library and explicit iCE40 mapping package."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1
from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest, encoded
from ..evidence import read_json
from ..stage8b.simulation.runner import edit, events
from ..stage46i import BIND, CASES, EXAMPLES, FILES, LIB
from ..stage46i.__main__ import mistakes
from ..stage46i.oracle import generate
from ..stage52.fixtures import copy_source
from ..stage60ram import MODEL
from . import ARCHIVE_REVISION, HERE, accepted, injections, stimulus
from .audit import audit
from .device import build


def check(work, c, compiler, library, extension, model):
    work.mkdir()
    top = c.name+".xum"
    copy_source(EXAMPLES/(c.name+".xdl"), work)
    (work/LIB).mkdir(parents=True)
    for file in FILES:
        src = file.with_suffix(".xdl") if library == V1 / LIB else file
        copy_source(library/src.name, work/LIB)
    cmd = [compiler, top, *BIND]
    rows, source = generate(c)
    previous = read_json(ARCHIVE_REVISION, "experiments/stage46i/results.json")
    require(source == previous["cases"][c.name]["inputs"], "different 46i input")
    commands = list(accepted(c, rows))
    require(len(commands) == source["updates"], "logical write disagreement")
    subprocess.run([compiler, "--extension", extension, "--emit", "extension-lock", "-o", "ram.lock"],
                   cwd=work, check=True, timeout=120)
    package = json.loads((work/"ram.lock").read_text())["packages"]["ice40.ram"]
    versions = {}
    file = work/LIB/(c.member+".xum")
    text = file.read_text()
    _, old, new, first = mistakes(c)["policy"]
    for variant in ("normal", "policy"):
        wrong = variant == "policy"
        if wrong:
            file.write_text(edit(text, old, new))
        try:
            output = events(work, cmd, rows, c.ports[1], expected=first if wrong else None)
            meta = build(work, c, cmd, model, extension, policy=wrong)
            versions[variant] = dict(meta, interpreter=sha256(output.encode()).hexdigest(),
                                     first=list(first) if wrong else None)
        finally:
            file.write_text(text)
    results, ledger = {}, dict(accepted=commands, observations={})
    for name, changes in injections(c).items():
        executable = "inject" if changes else name
        program = "".join(stimulus(c, rows, changes))
        (work/"stimulus.txt").write_text(program)
        proc = subprocess.run(["vvp", executable+".vvp"], cwd=work, check=True, capture_output=True,
                              text=True, timeout=120)
        require(not proc.stderr, proc.stderr)
        (work/(name+".log")).write_text(proc.stdout)
        result, writes = audit(c, rows, commands, name, changes, proc.stdout)
        ledger["observations"][name] = writes
        results[name] = result
    (work/"ledger.json").write_bytes(encoded(ledger))
    return dict(source=source, package=package["files"], stimulus=digest(work/"events.jsonl"),
                ledger=digest(work/"ledger.json"), variants=versions, runs=results)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--stdlib", type=Path, default=V1 / LIB)
    cli.add_argument("--extension", type=Path, default=Path("extensions/ice40/ram"))
    cli.add_argument("--out", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    model = Path(os.environ["XUMI_ICE_ROOT"]).resolve()/"share/yosys/ice40/cells_sim.v"
    require(digest(model) == MODEL, "different iCE40 simulation model")
    compiler = args.compiler.resolve(strict=True)
    extension = args.extension.resolve(strict=True)
    initial = digest(compiler)
    with TemporaryDirectory() as tmp:
        out = (args.out or Path(tmp)).resolve()
        out.mkdir(parents=True, exist_ok=True)
        require(not any(out.iterdir()), "expected empty output directory")
        cases = {c.name: check(out/c.name, c, compiler, args.stdlib, extension, model) for c in CASES}
        require(initial == digest(compiler), "compiler changed during run")
        result = dict(compiler=initial, cases=cases, model=MODEL, tools={
            name: digest(shutil.which(name)) for name in ("yosys", "iverilog", "vvp")})
        (out/"results.json").write_bytes(encoded(result))
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        require(result == dict(old, compiler=initial), "70 banked memory results changed")
        print("70 banked memories", initial, {k: v["runs"]["normal"]["check"]["observed"]
                                               for k, v in cases.items()})
    else:
        print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
