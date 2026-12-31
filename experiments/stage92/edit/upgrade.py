"""Replay archived answers on the frozen, mask-only and combined library roots."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from .archive import HERE, LIBRARY, digest, equal
from .__main__ import audit

MASK = HERE.parent / "mask/optimization/std/XMaskMerge.xdl"
DELAY = HERE.parent / "delay/optimization/std/XDelay.xdl"
ARCHIVE = HERE / "upgrade.json"


def inspect(exe, root):
    response = HERE / "responses/usinglib/final.xdl"
    ir = json.loads(subprocess.run(
        [exe, response, "--library-root", root, "--emit", "ir"],
        capture_output=True, check=True, timeout=30).stdout)
    definitions = ir["definitions"]
    pins = {}
    for key, module in definitions.items():
        ports = {pin: {k: signal[k] for k in ("role", "type", "width", "domain")}
                 for pin, signal in module["signals"].items() if signal["role"] in ("input", "output")}
        pins[key] = dict(ports=ports, params=module["parameters"], domains=module["domains"])
    pipe = definitions[ir["top"]]["instances"]["pipe"]
    delay = definitions[pipe["definition"]]
    equal(delay["parameters"], {"W": 10, "N": 3})
    return pins, {key: delay["signals"][key]["width"] for key in ("shifted", "stages")}


def evaluate(exe, root, reference):
    report = audit(exe, root)
    equal(report, reference)
    pins, widths = inspect(exe, root)
    run = report["replay"]["usinglib"]
    return dict(modules=report["modules"], trace=run["trace"], notices=run["notices"],
                first_faults={key: diff["sample"] for key, diff in run["first_faults"].items()},
                interface=digest(json.dumps(pins, sort_keys=True).encode()), **widths)


def compare(exe, library):
    frozen = json.loads((HERE / "results.json").read_text())
    replacement = json.loads((HERE / "replacement.json").read_text())
    combined = dict(replacement, modules=dict(replacement["modules"], XDelay=digest(DELAY.read_bytes())))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copytree(LIBRARY / "std", work / "std")
        result = dict(frozen=evaluate(exe, LIBRARY, frozen))
        shutil.copy(MASK, work / "std")
        result["mask"] = evaluate(exe, work, replacement)
        if library is None:
            shutil.copy(DELAY, work / "std")
            library = work
        result["combined"] = evaluate(exe, library, combined)
    for key, report in result.items():
        equal(report["stages"], 33)
        equal(report["shifted"], 33 if key == "combined" else 44)
        for field in ("interface", "trace", "first_faults", "notices"):
            equal(report[field], result["frozen"][field])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, help="complete root for the final comparison")
    parser.add_argument("--save", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    report = compare(args.compiler.resolve(), args.library_root)
    if args.save:
        save_report(args.save, json.dumps(report, indent=2, sort_keys=True) + "\n")
    else:
        equal(report, json.loads(ARCHIVE.read_text()))
    print("Both answers: 3116 cycles, eight faults, matching interfaces and notices on three roots.")
    print("Combined source:", args.library_root or "temporary mask and delay replacement")


if __name__ == "__main__":
    main()
