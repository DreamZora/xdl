"""Compare freshly produced integration reports to the original stage evidence."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..evidence import read_json

HERE = Path(__file__).resolve().parent
REVISION = "f3b234a12a433ff4776705cd6e443788608ae183619fdd0df9f30b13427a3f94"
REPORTS = {
    "range_checks": {"compiler_sha256": "default"},
    "stage12c": {"compilers.compiler": "default", "compilers.candidate": "types",
                 "compilers.orc": "both"},
    "stage12d": {"compiler": "default"},
    "stage12e": {"compiler": "default", "original_chain.engines.interpreter": "default"},
    "stage12f": {"compiler": "default"},
    "stage13": {"tools.compiler": "default", "tools.orc": "orc"},
    "reset_review": {"tools.compiler_sha256": "default"},
    "n4b/hardware": {"tools.compiler_sha256": "default"},
}


def validate(stage, data, programs):
    reference = read_json(REVISION, f"experiments/{stage}/results.json")
    if stage == "n4b/hardware":
        # Retain the entire source manifest, trace, replay and resource results
        # for the one profile and output that previously saw SIGSEGV.
        chosen = reference["profiles"]["irq_retry"]
        chosen["results"] = {"sv": chosen["results"]["sv"]}
        reference["profiles"] = {"irq_retry": chosen}
    for path, kind in REPORTS[stage].items():
        *names, field = path.split(".")
        at = reference
        for name in names:
            at = at[name]
        if field not in at:
            raise ValueError(f"{stage}: unknown fingerprint {path}")
        at[field] = programs[kind]
    if data != reference:
        raise ValueError(f"{stage}: result differs from stage archive")


def review(directory, programs):
    results = {}
    for stage in REPORTS:
        path = directory / (stage.split("/")[0] + ".json")
        raw = path.read_bytes()
        validate(stage, json.loads(raw), programs)
        results[stage] = sha256(raw).hexdigest()
    return dict(programs=programs, reports=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    for kind in ("default", "types", "both", "orc"):
        parser.add_argument("--" + kind, required=True, type=Path)
    args = vars(parser.parse_args())
    directory = args.pop("directory")
    programs = {name: sha256(path.read_bytes()).hexdigest() for name, path in args.items()}
    print(json.dumps(review(directory, programs), sort_keys=True, indent=2))
