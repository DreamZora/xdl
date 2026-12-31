"""Isolate the two additional gates and the per-bit mask in command dispatch."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage5.runner import edit
from experiments.stage97.components.state.traffic import dispatch
from .__main__ import HERE, run_case


def compare(compiler, jit):
    case, _ = dispatch(8, 5)
    report = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(HERE / "lib", work / "lib")
        leaf = work / "lib/trial/merge.xum"
        original = leaf.read_text()
        # This comparison is only valid behind the dispatch adapter. When both
        # inputs are idle it forces B.not_ready and never stores the output.
        for mask in (True, False):
            for both in (True, False):
                text = original
                if not mask:
                    text = edit(text, "valid ? (choose_b ? data_b : data_a) : 0",
                                "choose_b ? data_b : data_a")
                if not both:
                    text = edit(text, "ready_out & (choose_b | !valid_a)", "ready_out & choose_b")
                leaf.write_text(text)
                result = run_case(work, compiler, jit, "trial", case)
                name = ("zero" if mask else "raw") + ("_both" if both else "_only_a")
                report[name] = result["costs"]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("orc", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.compiler.resolve(strict=True), args.orc.resolve(strict=True)), indent=2))
