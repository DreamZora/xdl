"""Run the frozen hold-out and its historical control, then check transfer diagnostics."""
import argparse
import json
from pathlib import Path
import platform
from subprocess import check_output

from ...stage7d.measure import digest, version
from . import HERE
from .build import CURRENT, PUBLIC, ROOT, TARGET, executable
from .runs import runs
from .transfer import assessment, require


def frozen():
    # The experiment imports the original candidate implementations by their
    # normal paths. Fail if the implementations no longer match the freeze.
    paths = ("widths/front.py", "widths/front.patch", "ranges/analyze.py", "names/__init__.py",
             "resources/report.py", "resources/runner.py", "known/observe.py", "known/__main__.py")
    for suffix in paths:
        path = f"experiments/round2/{suffix}"
        expected = check_output(["git", "show", f"{CURRENT}:{path}"], cwd=ROOT)
        require((ROOT / path).read_bytes() == expected, f"frozen candidate changed: {path}")
    require((TARGET / "first.json").read_bytes() == (HERE / "first.json").read_bytes(), "new patch result")


def tools(quick):
    names = ("current", "current-orc", "trial", "trial-orc", "public")
    hashes = {k: digest(executable(k)) for k in names}
    tools = dict(python=platform.python_version(), current=CURRENT, public=PUBLIC, compilers=hashes)
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                     yosys=version("yosys", "-V"))
    return tools


def publish(matrix, binaries, quick, destination):
    result = dict(mode="quick" if quick else "full", tools=binaries, cases=matrix,
                  transfer=assessment(matrix, quick))
    require(tools(quick) == binaries, "compiler changed during test")
    if destination:
        destination.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    print(result["mode"], len(matrix), "runs. Frozen 8c patch failed. Historical control tested.")
    if not quick:
        print("Permanent mask: unexpected earlier post-synthesis difference retained on 4 targets.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--quick", action="store_true", help="short streams and compiler checks only")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    frozen()
    binaries = tools(args.quick)
    publish(runs(args.jobs, args.quick), binaries, args.quick, args.json)


if __name__ == "__main__":
    main()
