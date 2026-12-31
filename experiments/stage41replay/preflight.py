"""Build two Dispatch mappings for a standalone functional check without STA."""
import argparse
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, TYPICAL
from ..stage30c.measure import load, run
from ..stage35a import DRIVE, script
from ..stage40b import require, schedule
from ..stage40b.run import inputs
from . import replay, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--liberty", type=Path, required=True, help="SG13G2 Liberty directory")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    lib = args.liberty/f"sg13g2_stdcell_{TYPICAL}.lib"
    require(digest(lib) == LIBRARIES[TYPICAL], "wrong mapping library")
    parent = Path("target/stage41replay")
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="run-", dir=parent)).resolve()
    print(root, flush=True)
    tools = {tool: digest(shutil.which(tool)) for tool in ("yosys", "yosys-abc", "iverilog", "vvp")}
    report = dict(tools=dict(xumi=digest(compiler), **tools), cases={})
    for lag, fmt in ((2, "rtlil"), (3, "gates")):
        work = root/f"{fmt}-{lag}"
        inputs(work, schedule(), lag, None)
        design = run(work, compiler, "Dispatch.xum", "--lib", "Probe.xum", "-P", f"L={lag}", "--emit", fmt)
        (work/"design.il").write_text(design)
        (work/"abc.constr").write_text(DRIVE)
        (work/"map.ys").write_text(script("size").replace("Probe", "Dispatch"))
        shutil.copyfile(lib, work/"map.lib")
        (work/"map.log").write_text(run(work, "yosys", "-s", "map.ys"))
        result = replay(work, lag)
        verify(result, lag)
        files = {p: digest(work/p) for p in ("Dispatch.xum", "Probe.xum", "design.il", "abc.constr", "map.ys")}
        report["cases"][fmt] = dict(files=files, replay=result)
        print(fmt, lag, result["events"], result["trace"], flush=True)
    (root/"report.json").write_bytes(encoded(report))
    if args.compare:
        prior = load(Path(__file__).with_name("report.json"))
        print("different compiler build", prior["tools"]["xumi"] != report["tools"]["xumi"])
        prior["tools"]["xumi"] = report["tools"]["xumi"]
        require(prior == report, "changed preflight data")


if __name__ == "__main__":
    main()
