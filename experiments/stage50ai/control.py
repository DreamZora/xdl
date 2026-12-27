"""Measure the actual first drafts and the two missing B control/product combinations."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from shutil import which

from ..stage33b.__main__ import digest
from ..stage39c import require
from ..stage45ai.hardware import FORMATS
from ..stage48ai.depth import inspect
from . import FILES, HERE, TASKS, WIDTHS
from .hardware import hardware
from .oracle import design


def alternative(task):
    # Exchange only the delta computation. Keep the product and state untouched.
    def split(label):
        src = (HERE/"answers"/label/"first"/FILES["b"]).read_text()
        prefix = src.index("        let sample")
        suffix = src.index("        let result" if label.endswith("native") else "        inst scale")
        return src[:prefix], src[prefix:suffix], src[suffix:]

    before, _, after = split(task)
    other = "b-native" if task.endswith("library") else "b-library"
    return before+split(other)[1]+after


def measure(work, task, width, candidate, fmt, first):
    top = design(task[0], width).top
    name = f"{width[0]}x{width[1]}-{fmt}"
    case = dict(first=inspect(work/(task+"-first")/name, top, width, first))
    if task.startswith("b-"):
        path = work/(task+"-other")
        swapped = hardware(path, task, width, candidate, fmt)
        require(swapped["trace"] == first["trace"], "changed expected outputs")
        require(swapped["ff"] == first["ff"], "changed register count")
        case["control"] = swapped | inspect(path/name, top, width, swapped)
    return case


def collect(work, candidate, workers, data):
    for tool, checksum in data["tools"].items():
        require(digest(Path(which(tool))) == checksum, tool)
    jobs, report = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for task in TASKS:
            if task.startswith("b-"):
                path = work/(task+"-other")
                path.mkdir()
                (path/FILES["b"]).write_text(alternative(task))
            answers = data["answers"][task]["first"]["cases"]
            for width in WIDTHS:
                key = f"{width[0]}x{width[1]}"
                report.setdefault(task, {})[key] = {}
                for fmt in FORMATS:
                    first = answers[key]["hardware"][fmt]
                    jobs[task, key, fmt] = pool.submit(measure, work, task, width, candidate, fmt, first)
        for (task, key, fmt), job in jobs.items():
            report[task][key][fmt] = job.result()
    (work/"control.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    work = args.run.resolve()
    candidate = args.candidate.resolve(strict=True)
    data = json.loads((work/"results.json").read_bytes())
    frozen = json.loads((HERE/"results.json").read_bytes())
    require(digest(candidate) == data["compilers"]["candidate"], "different build in current run")
    print("different builds", frozen.pop("compilers") != data.pop("compilers"))
    require(data == frozen, "wrong first drafts or tools")
    report = collect(work, candidate, args.jobs, data)
    if args.compare:
        require(report == json.loads((HERE/"control.json").read_bytes()), "changed hardware or depth")
    print("96 first-draft mappings and 48 additional mappings compared")


if __name__ == "__main__":
    main()
