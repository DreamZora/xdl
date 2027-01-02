"""Extract observations, produce each Xumi delivery and compare in separate sandboxes."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run

REVISION = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"
HERE = Path(__file__).resolve().parent
FEEDBACK = HERE.parents[2]/"stage187/logic/scarce/feedback"
DIVIDER = HERE.parents[1]/"tdcarry/divider.xum"


def events():
    # Establish a known asynchronous state, release twice, assert at a stopped high clock.
    for clk, key, value in [(0,0,None),(1,0,1),(1,1,1),(0,1,1),(1,1,1),(0,1,1),(1,1,0),
                            (1,0,1),(1,1,1),(0,1,1),(1,1,1),(0,1,1),(1,1,0)]:
        row = dict(inputs=dict(clk=clk, key_n=key))
        if value is not None:
            row["expect"] = dict(q=value)
        yield json.dumps(row)+"\n"


def exercise(args, model):
    exe = (args.kit/"xumi").resolve(strict=True)
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    native = args.out/"native"
    native.mkdir()
    save_report(args.out/"events.jsonl", "".join(events()))
    sim = run(["--bind", native, "/work", *shared, "--ro-bind", args.out/"events.jsonl", "/events",
               "--ro-bind", HERE/"release_chain.xum", "/release_chain.xum",
               "/xumi", "/release_chain.xum", "--events", "/events"], args.out/"sim.log")
    require(sim.returncode == 0, "event replay")
    record = json.loads(sim.stdout.splitlines()[-1])
    require(record == dict(engine="interpreter", status="ok", events=13, checked=12), "event count")
    rejected = []
    for case in ("original", "late", "hold", "edge", "ranked", "restored",
                 "divider", "gap", "ranked-divider", "restored-divider",
                 "complete_paths", "no_inverter", "no_early", "no_carry", "ranked-complete_paths",
                 "restored-complete_paths"):
        src = case.partition("-")[2] or case
        if src in ("ranked", "restored"):
            src = "original"
        full = src not in ("original", "late", "hold", "edge")
        ranked = case.startswith("ranked")
        task = ["--opt", "timing-2"] if ranked else []
        source, pins = (DIVIDER, FEEDBACK) if full else (HERE/"release_chain.xum", HERE)
        timing = ["--ro-bind", HERE/"divider.xumt", "/top.xumt"] if full else []
        if full:
            task.extend(["--timing", "/top.xumt"])
        work = native/case
        work.mkdir()
        result = run(["--bind", work, "/work", *shared, *timing, "--ro-bind", source, "/top.xum",
                      "--ro-bind", pins/"pins.json", "/pins.json",
                      "--ro-bind", model/(src+".toml"), "/part/device.toml",
                      "/xumi", "implement", "/top.xum", "--device-data", "/part",
                      "--pins", "/pins.json", "--out", "delivery", *task], args.out/(case+".log"))
        if case == "edge" or ranked:
            require(result.returncode == 1 and "E_IMPLEMENT" in result.stderr and not (work/"delivery").exists(),
                    "rejection: "+case)
            rejected.append(case)
        else:
            require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", case)
    return dict(replay=record, rejected=rejected)


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("sample", "kit", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions version")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    model = args.out/"model"
    model.mkdir()
    reports = [*inspector(), "--ro-bind", HERE/"measuring.py", "/measuring.py",
               "--ro-bind", HERE.parent/"paths.py", "/paths.py"]
    data = (args.sample/"td").resolve(strict=True)
    for name in ("design.pnl", "combined.sdf", "slow.sdf", "fast.sdf"):
        reports.extend(["--ro-bind", data/name, "/"+name])
    build = run([*reports, "--ro-bind", HERE/"prepare.py", "/prepare.py",
                 "--ro-bind", HERE/"data.py", "/data.py",
                 "--ro-bind", HERE/"chain.toml", "/chain.toml", "--bind", model, "/model",
                 "--ro-bind", FEEDBACK/"device.toml", "/feedback.toml",
                 "/usr/bin/python3", "-SB", "/prepare.py"], args.out/"prepare.log")
    require(build.returncode == 0, "SDF preparation")
    state = exercise(args, model)
    review = run([*reports, "--ro-bind", args.out/"native", "/native",
                  "--ro-bind", HERE/"verify.py", "/verify.py",
                  "/usr/bin/python3", "-SB", "/verify.py"], args.out/"verify.log")
    require(review.returncode == 0, "independent early/late replay")
    state.update(json.loads(review.stdout), revision=REVISION, board="not_run", signoff="incomplete")
    save_report(args.out/"report.json", json.dumps(state, indent=2)+"\n")


if __name__ == "__main__":
    main()
