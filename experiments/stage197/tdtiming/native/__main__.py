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
PROFILES = [f"{name}-{level}" for name in ("area", "balanced", "timing") for level in range(1, 4)]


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
    probe = DIVIDER.read_text()
    for token in ("out q: uint[23] @sys, ", "        drive q = count\n"):
        require(probe.count(token) == 1, "counter probe interface")
        probe = probe.replace(token, "")
    save_report(args.out/"board.xum", probe)
    save_report(args.out/"pins.json", json.dumps(dict(part="feedback", package="p3",
                                                     pins={"clk":"34","key_n":"50","led":"23"})))
    rejected = []
    for case in ("original", "late", "hold", "edge", "ranked", "restored",
                 "divider", "gap", "ranked-divider", "restored-divider",
                 "complete_paths", "no_inverter", "no_early", "no_carry", "ranked-complete_paths",
                 "restored-complete_paths", "board", "disconnected", "changed-board",
                 *PROFILES, "restored-board"):
        src = case.partition("-")[2] or case
        if case in PROFILES:
            src = "board"
        if src in ("ranked", "restored"):
            src = "original"
        full = src not in ("original", "late", "hold", "edge")
        ranked = case.startswith("ranked") or case in PROFILES
        task = ["--opt", case if case in PROFILES else "timing-2"] if ranked else []
        source, pins = (DIVIDER, FEEDBACK) if full else (HERE/"release_chain.xum", HERE)
        if src in ("board", "disconnected"):
            source, pins = args.out/"board.xum", args.out
        if case == "changed-board":
            task.extend(["-P", "KEY=2"])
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
        if case in ("edge", "disconnected") or ranked:
            require(result.returncode == 1 and "E_IMPLEMENT" in result.stderr and not (work/"delivery").exists(),
                    "rejection: "+case)
            if ranked:
                require("no eligible candidate" in result.stderr and "missing pulse requirement" in result.stderr,
                        "ranked rejection: "+case)
            if case == "disconnected":
                require(any("no path between" in line and "terminal.O" in line for line in result.stderr.split(";")),
                        "disconnected pad enable")
            if case in PROFILES:
                decision = json.loads(result.stderr.partition("no eligible candidate: ")[2])
                require(decision["winner"] is None and decision["candidates"], "ranked winners")
                for candidate in decision["candidates"]:
                    for name in ("slow", "fast"):
                        reasons = [r for r in candidate["rejected"] if r.startswith(name+": ")]
                        for message, count in (("missing pulse requirement", 54),
                                               ("missing asynchronous release budget", 4),
                                               ("unconstrained output led", 2)):
                            require(sum(message in r for r in reasons) == count, "incomplete profile reasons")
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
