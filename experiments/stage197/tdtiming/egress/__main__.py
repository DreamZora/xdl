"""Check the direct P23 output of the TD-paired three-pin divider offline."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..native.__main__ import DIVIDER, FEEDBACK, PROFILES

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"native"


def inputs(out):
    source = DIVIDER.read_text()
    for token in ("out q: uint[23] @sys, ", "        drive q = count\n"):
        require(source.count(token) == 1, "counter probe interface")
        source = source.replace(token, "")
    save_report(out/"board.xum", source)
    save_report(out/"pins.json", json.dumps(dict(part="feedback", package="p3",
                                               pins={"clk":"34","key_n":"50","led":"23"})))
    window = (HERE/"window.xumt").read_text()
    require(window.count("max 125ps") == 1, "specified external test budget")
    save_report(out/"tight.xumt", window.replace("max 125ps", "max 12509ps"))


def exercise(out, exe):
    inputs(out)
    shared = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work",
              "--ro-bind", out/"board.xum", "/top.xum", "--ro-bind", out/"pins.json", "/pins.json"]
    command = ["/xumi", "implement", "/top.xum", "--timing", "/top.xumt", "--device-data", "/part",
               "--pins", "/pins.json", "--out", "delivery"]
    native = out/"native"
    native.mkdir()

    def deliver(case, model, timing, options=()):
        work = native/case
        work.mkdir()
        result = run(["--bind", work, "/work", *shared, "--ro-bind", timing, "/top.xumt",
                      "--ro-bind", out/"model"/(model+".toml"), "/part/device.toml",
                      *command, *options], out/(case+".log"))
        if not result.returncode:
            require(not options and json.loads(result.stdout)["implementation"] == "native", case)
            return None
        require(result.returncode == 1 and not (work/"delivery").exists(), "rejection: "+case)
        return result.stderr

    original, window = OLD/"divider.xumt", HERE/"window.xumt"
    for case, model, budget in (("board", "board", original), ("actual", "included", original),
                                ("window", "included", window), ("tight", "included", out/"tight.xumt"),
                                ("withdrawn", "board", window)):
        require(deliver(case, model, budget) is None, case)
    for case in ("wrong", "absent", "slow_only_min", "fast_only_max", "detour"):
        require(deliver(case, case, window) is None, case)
    invalid = {"zero":"expected 0 < min", "unknown":"included_in_tcq", "not_register":"included_in_tcq"}
    for case, token in invalid.items():
        error = deliver(case, case, window)
        require(error and "E_DEVICE_DATA" in error and token in error, case)
    for profile in PROFILES:
        error = deliver(profile, "included", original, ["--opt", profile])
        require(error and "E_IMPLEMENT: no eligible candidate" in error, profile)
        decision = json.loads(error.partition("no eligible candidate: ")[2])
        require(decision["winner"] is None and decision["candidates"], profile)
        for candidate in decision["candidates"]:
            for corner in ("slow", "fast"):
                reasons = [r for r in candidate["rejected"] if r.startswith(corner+": ")]
                require(len(reasons) == 60 and not any("missing comb" in r for r in reasons), profile)
                for term, count in (("missing pulse requirement", 54), ("missing asynchronous release budget", 4),
                                    ("unconstrained output led", 2)):
                    require(sum(term in r for r in reasons) == count, profile)
    require(deliver("restored", "included", original) is None, "restoration")
    return dict(invalid_packages=list(invalid), rejected_profiles=PROFILES)


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("kit", "sample", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--revision", required=True)
    args = cli.parse_args()
    require(re.fullmatch(r"[0-9a-f]{64}", args.revision) and
            (args.kit/"revision.txt").read_text().strip() == args.revision, "Actions revision")
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    model = out/"model"
    model.mkdir()
    reader = [*inspector(), "--ro-bind", OLD/"measuring.py", "/measuring.py",
              "--ro-bind", HERE.parent/"paths.py", "/paths.py"]
    for name in ("design.pnl", "slow.sdf", "fast.sdf", "combined.sdf"):
        reader.extend(["--ro-bind", (args.sample/"td"/name).resolve(strict=True), "/"+name])
    prepared = run([*reader, "--ro-bind", OLD/"prepare.py", "/prepare.py",
                    "--ro-bind", OLD/"data.py", "/data.py", "--ro-bind", OLD/"chain.toml", "/chain.toml",
                    "--ro-bind", FEEDBACK/"device.toml", "/feedback.toml", "--bind", model, "/model",
                    "--ro-bind", HERE/"generate.py", "/generate.py", "/usr/bin/python3", "-SB", "/generate.py"],
                   out/"generate.log")
    require(prepared.returncode == 0, "same SDF data")
    state = exercise(out, (args.kit/"xumi").resolve(strict=True))
    review = run([*reader, "--ro-bind", out/"native", "/native", "--ro-bind", OLD/"verify.py", "/verify.py",
                  "--ro-bind", HERE/"audit.py", "/audit.py", "/usr/bin/python3", "-SB", "/audit.py"],
                 out/"audit.log")
    require(review.returncode == 0, "output audit")
    state.update(json.loads(review.stdout), revision=args.revision, board="not_run", signoff="incomplete")
    save_report(out/"report.json", json.dumps(state, indent=2)+"\n")


if __name__ == "__main__":
    main()
