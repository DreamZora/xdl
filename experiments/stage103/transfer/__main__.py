"""Rebuild the frozen starts and submissions, and check them against the original reports."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ...evidence import snapshot
from .sealed.check import ORDER, check, native, run, test

HERE = Path(__file__).resolve().parent
DATA = HERE.parents[2] / "docs/measurements/stage-103/transfer"


def read(name):
    return json.loads((DATA / name).read_text())


def compare(label, current, expected):
    if current != expected:
        raise ValueError(f"{label}: {current!r} != {expected!r}")


def replay(lang, source, *, equality=False):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        src = work / "src"
        shutil.copytree(HERE / "sealed" / lang, src)
        dut = src / source.name
        shutil.copyfile(source, dut)
        if equality:
            expression = "bit_at(changed, 0) & bit_at(changed, 1)"
            text = dut.read_text()
            compare("fault expression", text.count(expression), 1)
            dut.write_text(text.replace(expression, "changed == 3"))
        run(src, "sh", "build.sh", work)
        result = {"sv": check(work / "Trial.sv")}
        if lang == "xdl":
            result.update(native(dut, os.environ["XDL103"], work, True))
        return result


def rejected_draft():
    entry = HERE / "answers/xdl/try-1"
    with TemporaryDirectory() as tmp:
        result = subprocess.run(["sh", HERE / "sealed/xdl/build.sh", tmp], cwd=entry,
                                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=90)
    compare("XDL first exit", result.returncode, 1)
    compare("XDL first diagnostic", result.stdout, (DATA / "xdl/try-1/public.txt").read_text())
    repaired = (entry.parent / "try-2/Trial.xdl").read_text()
    compare("XDL repair", (entry / "Trial.xdl").read_text().replace("step", "moved"), repaired)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    os.environ.update(XDL103=str(args.compiler.resolve()), TOOLS=str(Path("target/stage94").resolve()))
    compare("starts and faults", test(), read("baseline.json"))
    rejected_draft()
    collected = read("collection.json")
    for lang in ORDER:
        record = collected[lang]
        count = 2 if lang == "xdl" else 1
        for number in range(1, count + 1):
            entry = Path(lang) / f"try-{number}"
            times = read(entry / "timing.json")
            passed = number == count
            compare(str(entry), [x[3] for x in times], [0, 0, 0] if passed else [1])
            compare(str(entry), "smoke OK" in (DATA / entry / "public.txt").read_text(), passed)
        source, = (HERE / "answers" / entry).glob("Trial.*")
        compare(lang, replay(lang, source), record["result"])
        elapsed = (times[-1][2] - record["start_ns"]) / 1e9
        total = (record["hidden_end_ns"] - record["start_ns"]) / 1e9
        print(f"{lang}: {count} draft(s); recorded submission {elapsed:.3f}s, acceptance {total:.3f}s")
    control = Path("experiments/stage103/transfer/control/Trial.xdl")
    revision = "3c2834c1d1458aa52eb7c12d09cc7557d119da2b3054738acd7ddce39917bb55"
    with snapshot(revision, control) as frozen:
        for name in ("control", "equality"):
            actual = replay("xdl", frozen / control, equality=name == "equality")
            compare(name, actual, read(name + ".json"))
    print("Starts, faults, original submissions and both post-submission controls match.")


if __name__ == "__main__":
    main()
