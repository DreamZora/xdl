"""Keep an unoccupied FIFO tail instead of clearing its unobservable data bits."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from .check import check, run
from .hx8k import device
from .spec import FIFO

OLD = "        let shifted = pop ? shr(slots, W) : slots"
HOLD = """        if D == 1 {
            let shifted = slots
        } else {
            let moved = cat(slice(slots, D * W - 1, (D - 1) * W), slice(slots, D * W - 1, W))
            let shifted = pop ? moved : slots
        }"""


def evaluate(compiler):
    source = Path(__file__).with_name("xumi").joinpath("fifo.xum").read_text()
    if source.count(OLD) != 1:
        raise ValueError("frozen FIFO source changed")
    report = {}
    for key, (w, d, replace) in FIFO.items():
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "fifo.xum").write_text(source.replace(OLD, HOLD))
            cmd = [compiler, "fifo.xum", "-P", f"W={w}", "-P", f"D={d}",
                   "-P", f"POLICY={1 + replace}"]
            paths = {}
            for fmt, file in (("sv", "held.sv"), ("v", "held.v"),
                              ("rtlil", "word.il"), ("gates", "gates.il")):
                run(work, *cmd, "--emit", fmt, "-o", file)
                paths[fmt] = check(work, work / file, key, synth=True)
                if fmt == "sv":
                    paths[fmt]["device"] = device(work, key, paths[fmt]["steps"])
            report[key] = paths
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/stage94/xumi/target/release/xdl"))
    args = parser.parse_args()
    print(json.dumps(evaluate(args.compiler.resolve(strict=True)), indent=2, ensure_ascii=False))
