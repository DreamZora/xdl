"""Check completeness of a run and list actual differences from the public baseline."""
import json
from pathlib import Path
import sys

from .faults import FAULTS
from .hx8k import SEEDS
from .spec import ARRAY, BUS, IDS, cases

BASELINE = Path("docs/measurements/stage-94/baseline.json")


def review(path):
    original = json.loads(BASELINE.read_text())
    # Match the pre-rename, immutable baseline by its recorded language key.
    report = json.loads(Path(path).read_text())
    original["xumi"] = original.pop("xdl")
    if "xdl" in report and "xumi" not in report:
        report["xumi"] = report.pop("xdl")
    expected = {key: sum(1 for _ in cases(key)) for key in IDS}
    if set(report) != {"xumi", "chisel", "spinal", "veryl"}:
        raise ValueError("incorrect language inventory")
    for lang, results in report.items():
        if set(results) != set(IDS) | {"faults"} or set(results["faults"]) != set(FAULTS):
            raise ValueError(f"{lang}: incomplete cases or fault suite")
        if results["faults"] != original[lang]["faults"]:
            raise ValueError(f"{lang}: fault signature changed")
        for key, count in expected.items():
            case = results[key]
            if (case["steps"], case["net_steps"], case["device"]["mapped_steps"]) != (count,) * 3:
                raise ValueError(f"{lang}/{key}: incomplete replay")
            if lang in ("xumi", "veryl") and case["native"]["steps"] != count:
                raise ValueError(f"{lang}/{key}: incomplete native simulation")
            if lang == "xumi":
                if set(case["additional"]) != {".v", ".il", ".gates.il"}:
                    raise ValueError(f"{key}: incorrect Xumi output inventory")
                for output in case["additional"].values():
                    if (output["steps"], output["net_steps"]) != (count, count):
                        raise ValueError(f"{key}: incomplete additional output")
            if key in BUS and case["firmware"] != original[lang][key]["firmware"]:
                raise ValueError(f"{lang}/{key}: CPU observations changed")
            if key == "cdc" and case["synchronizers"] != original[lang][key]["synchronizers"]:
                raise ValueError(f"{lang}: synchronizers changed")
            routes = case["device"]["routes"]
            if set(routes) != {str(seed) for seed in SEEDS}:
                raise ValueError(f"{lang}/{key}: missing seeds")
            for route in routes.values():
                if key in ARRAY:
                    if route != {"capacity": "SB_IO"}:
                        raise ValueError(f"{lang}/{key}: revisit pin-capacity boundary")
                elif not route["logic_cells"]:
                    raise ValueError(f"{lang}/{key}: empty placement")
        print(lang, sum(expected.values()), "steps,", len(FAULTS), "faults")
    changed = [(lang, key) for lang in report for key in IDS if report[lang][key] != original[lang][key]]
    print("changed reports:", changed)
    return changed


if __name__ == "__main__":
    review(sys.argv[1])
