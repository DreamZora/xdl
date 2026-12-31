"""Exercise an always-running selector behind a cancellable, backpressured interface."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from ..stage30c.measure import load
from . import HERE, require, schedule
from .run import FAULTS, SYNTH, measure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    root = Path("target/stage40b")
    root.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=root, prefix="run-")).resolve()
    print(root, flush=True)
    compiler = args.compiler.resolve(strict=True)
    tools = dict(xumi=compiler, **{k: Path(shutil.which(k)) for k in ("iverilog", "vvp", "yosys")})
    identities = {k: digest(p) for k, p in tools.items()}
    rows = schedule()

    def run_case(case):
        lag, fault = case
        label = f"{lag}-{fault or 'normal'}"
        result = measure(root/label, compiler, rows, lag, fault)
        print(label, result["first"] or result["stats"], flush=True)
        return label, result

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        cases = dict(pool.map(run_case, product((2, 3), [None, *FAULTS])))
    require({k: digest(p) for k, p in tools.items()} == identities, "changed tool during replay")
    require(cases["2-normal"]["files"]["stim.txt"] == cases["3-normal"]["files"]["stim.txt"],
            "different inputs")
    report = dict(cases=cases, tools=identities, synth=SYNTH)
    (root/"results.json").write_bytes(encoded(report))
    if args.compare:
        prior = load(HERE/"results.json")
        print("different compiler build", prior["tools"]["xumi"] != identities["xumi"])
        prior["tools"]["xumi"] = identities["xumi"]
        require(report == prior, "different compiler outputs, simulations, resources or hardware tools")


if __name__ == "__main__":
    main()
