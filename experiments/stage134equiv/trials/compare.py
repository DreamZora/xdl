"""Developer oracle: compare historical seeds, independent models and native scores."""

from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from experiments.stage25.models import CASES
from xumi_tools.verify.formal import interface
from xumi_tools.verify.trials import Frame, score, stimulus


def compare(binary, name, case, seed, trials):
    library = ["--library-root", "examples/imports"] if name == "AlarmPanel" else []
    command = [binary, case.source, *library]
    top = interface(command)
    count = 4096 if name == "Adder" else 512
    expected = stimulus(top, seed, count)
    generated = subprocess.check_output(
        [binary, "verify", "stimulus", case.source, *library, "--seed", str(seed), "--count", str(count)]
    )
    if json.loads(generated)["inputs"] != expected:
        raise ValueError(f"{name} seed {seed}: different input sequence")

    rules = json.loads(Path(__file__).with_name(name.lower() + ".json").read_text())
    if name == "Adder":
        rules["coverage"] = {
            "cin_zero": {"inputs.cin": 0},
            "cin_one": {"inputs.cin": 1},
            "carry": {"after.carry": 1},
            "cin_causes_carry": {"inputs.cin": 1, "after.carry": 1, "after.sum_out": 0},
        }
    elif name == "Elastic":
        accepted = {"inputs.rst": 0, "before.valid_out": 1, "inputs.ready_out": 1}
        rules["coverage"]["replace"] = {**accepted, "inputs.valid_in": 1}
        rules["coverage"]["drain"] = {**accepted, "inputs.valid_in": 0}
    rows = [
        Frame(i, x, before, after)
        for i, (x, (before, after)) in enumerate(
            zip(expected, case.reference(expected), strict=True), 1
        )
    ]
    rules["seed"] = seed
    rules["frames"] = [dict(before=row.before, after=row.after) for row in rows]
    trials.write_text(json.dumps(rules))
    report = json.loads(subprocess.check_output(
        [binary, "verify", "score", case.source, *library, "--trials", trials]
    ))
    for key, value in score(top, rows, case.reference, case.monitor, case.events).items():
        if report[key] != value:
            raise ValueError(f"{name} seed {seed}: {key}: {report[key]} != {value}")
    return Counter(samples=count, activation=report["counts"]["activation"],
                   **{key: data["hits"] for key, data in report["coverage"].items()})


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        for name, case in CASES.items():
            counts = Counter()
            for seed in (2501, 2502, 2503):
                counts.update(compare(sys.argv[1], name, case, seed, Path(directory) / "trial data.json"))
            print(f"{name}: {dict(counts)}")
