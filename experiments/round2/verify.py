"""Compare an entire same-build replay with the frozen second-round evidence."""
import argparse
import json
from pathlib import Path

from ..stage7d.measure import digest
from .__main__ import GROUPS


def evidence(name, data):
    # Keep pair counts and all untimed measurements, including output sizes.
    if name == "known":
        for key in ("load_start", "load_end"):
            data.pop(key)
        for case in data["cases"].values():
            for sample in case["samples"]:
                for variant in ("plain", "bits"):
                    for key in ("pipe_ns", "cli_ns", "check_ns", "checked_ns"):
                        if sample[variant].pop(key) <= 0:
                            raise ValueError(f"invalid {name} measurement")
    if name == "resources":
        for changes in data["runs"].values():
            for record in changes.values():
                if "cost" not in record:
                    continue
                values = record["cost"]["samples_ns"]
                if any(t <= 0 for sample in values for t in sample):
                    raise ValueError("invalid resource costs")
                record["cost"]["samples_ns"] = [len(sample) for sample in values]
    return json.dumps(data, sort_keys=True)


def compare(folder):
    summary = json.loads((folder / "summary.json").read_text())
    names = [name for tasks in GROUPS.values() for name in tasks]
    if summary["quick"] is not False or summary["reports"].keys() != set(names):
        raise ValueError("expected a complete full run")
    archive = Path(__file__).parent
    refs = json.loads((archive / "widths/results.json").read_text())["sha256"]
    orc = json.loads((archive / "elastic/results.json").read_text())["engines"]["orc"]
    expected = dict(orc=orc, compiler=refs["original"], candidate=refs["candidate"],
                    candidate_orc=refs["candidate_orc"])
    if summary["binaries"] != expected:
        raise ValueError("different compiler builds. Inspect the reports separately")
    for name in names:
        path = folder / (name + ".json")
        if digest(path) != summary["reports"][name]:
            raise ValueError(f"changed file {path}")
        before = archive / name / "results.json"
        if name in ("known", "resources"):
            same = evidence(name, json.loads(before.read_text())) == evidence(name, json.loads(path.read_text()))
        else:
            same = before.read_bytes() == path.read_bytes()
        if not same:
            raise ValueError(f"{name} differs. Check tool versions, inputs and results")
    return len(names)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(f"{compare(args.folder)} reports matched")
