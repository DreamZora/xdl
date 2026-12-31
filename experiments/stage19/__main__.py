"""Compare freshly generated reports, including compiler identities, to the selected profiles."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..evidence import read_json

ROOT = Path(__file__).resolve().parent.parent
REVISION = "80f31b80eaf1a61d97513c74abd4da60d5d0324b995e2a32efefbdb0b879a672"
DEFAULT = {"compiler": "default"}
ENGINES = {"tools.compiler": "default", "tools.orc": "orc"}
CASES = {
    "imports": ("import_usage/results", ENGINES),
    "ram": ("ram_defined/results", DEFAULT),
    "stage12c": ("ram_defined/stage12c", {"compilers.compiler": "default",
                                          "compilers.candidate": "types", "compilers.orc": "both"}),
    "narrow": ("narrow_fix/results", ENGINES),
    "stage13": ("narrow_fix/current13", ENGINES),
    "stage17": ("narrow_fix/current17", DEFAULT),
}


def expected(name, programs):
    archive, slots = CASES[name]
    return bind(REVISION, archive, slots, programs)


def bind(revision, archive, slots, programs):
    data = read_json(revision, f"experiments/{archive}.json")
    for key, kind in slots.items():
        *parents, leaf = key.split(".")
        target = data
        for part in parents:
            target = target[part]
        if leaf not in target:
            raise ValueError(f"{archive}: missing {key}")
        target[leaf] = programs[kind]
    return data


def verify(folder, programs):
    reports = {}
    for name in CASES:
        data = (folder / (name + ".json")).read_bytes()
        reference = json.dumps(expected(name, programs), sort_keys=True, indent=2) + "\n"
        if data != reference.encode():
            raise ValueError(f"{name}: unexpected change in current report")
        reports[name] = sha256(data).hexdigest()
    return dict(programs=programs, reports=reports)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    for kind in ("default", "orc", "types", "both"):
        parser.add_argument("--" + kind, type=Path, required=True)
    opts = vars(parser.parse_args())
    directory = opts.pop("folder")
    binaries = {key: sha256(file.read_bytes()).hexdigest() for key, file in opts.items()}
    print(json.dumps(verify(directory, binaries), sort_keys=True, indent=2))
