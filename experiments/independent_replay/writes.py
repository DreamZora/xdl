"""Trace the small V1 responses separately. Never include tracing in timed runs."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..f62verify.initial import COMPILER as PREVIOUS
from ..patch_release import COMPILER, digest, encode, require
from ..release_perf import BASE
from ..stage87mixed import CASES, fixture
from ..stage87mixed.checks import sequence

HERE = Path(__file__).resolve().parent
PROGRAMS = {"reference": BASE, "before": PREVIOUS, "release": COMPILER}


def audit(report):
    require(report["programs"] == PROGRAMS and set(report["cases"]) == set(CASES), "programs")
    for name, case in report["cases"].items():
        steps = list(sequence(fixture(name)))
        steps = [steps[0], steps[1], steps[3], steps[4], steps[5]]
        golden = b"".join(s[2] for s in steps)
        require(case["response"] == digest(golden) and
                case["request"] == digest(b"".join(s[1] for s in steps)), "wrong exchange")
        for label in PROGRAMS:
            # Small replies fit in the line buffer. The mismatch reply may span writes.
            pos = 0
            for step, _, reply in steps:
                lengths = case[label][step]
                require(sum(lengths) == len(reply) and min(lengths) > 0, "wrong reply length")
                if step in ("source", "cold", "reuse", "repair"):
                    expected = [len(reply)-1, 1] if label == "before" else [len(reply)]
                    require(lengths == expected, "changed short reply framing")
                pos += sum(lengths)
            require(pos == len(golden), "omitted replies")


def capture(executables):
    programs = dict(zip(PROGRAMS, [p.resolve() for p in executables], strict=True))
    require({k: digest(p.read_bytes()) for k, p in programs.items()} == PROGRAMS, "executables")
    cases = {}
    for name in CASES:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            steps = list(sequence(fixture(name, root), root=root))
            steps = [steps[0], steps[1], steps[3], steps[4], steps[5]]
            request = b"".join(s[1] for s in steps)
            expected = b"".join(s[2] for s in steps)
            row = cases[name] = dict(request=digest(request), response=digest(expected))
            for label, exe in programs.items():
                log = root / "writes"
                run = subprocess.run(["strace", "-qq", "-s", "0", "-e", "trace=write,writev",
                                      "-o", log, exe, "--session-v1"], cwd=root,
                                     input=request, capture_output=True)
                require(run.returncode == 1 and not run.stderr and run.stdout == expected,
                        f"{label} {name} expected one deliberate mismatch and exact recovery")
                sizes = [int(n) for n in re.findall(r"^writev?\(1, .* = (\d+)$", log.read_text(), re.M)]
                row[label] = {}
                for step, _, answer in steps:
                    remain = len(answer)
                    part = row[label][step] = []
                    while remain > 0 and sizes:
                        part.append(sizes.pop(0))
                        remain -= part[-1]
                    require(not remain, f"{name} {step} boundary")
                require(not sizes, "extra writes")
    return dict(programs=PROGRAMS, cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("programs", type=Path, nargs="*")
    args = parser.parse_args()
    report = capture(args.programs) if args.programs else json.loads((HERE/"writes.json").read_bytes())
    audit(report)
    print(encode(report).decode(), end="")
