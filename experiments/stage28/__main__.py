"""Compare the integrated builds with the stage 19 and stage 20–26 archives."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from experiments.stage19.__main__ import DEFAULT, ENGINES, bind, verify as verify19

# Only explicit executable identity fields vary. Preserve tool versions, failures,
# witness traces, output identities, names and resource counts in the comparison.
REVISION = "0c6e7f33b841ea8264e0d06bf66e3f2828c82f8cc64844d9ab3cdb298b3851e4"
CASES = {
    "20a": ("stage20a/native", {"baseline": "old", **DEFAULT}),
    "21": ("stage21/results", DEFAULT),
    "22": ("stage22/results", ENGINES),
    "25": ("stage25/results", {"baseline.sha256": "old", "compiler.sha256": "default"}),
    "26full": ("stage26cpu/results", {"tools.baseline_sha256": "old",
                                      "tools.compiler_sha256": "default"}),
    "26pkg": ("stage26cpu/workspace", {"compiler_sha256": "default"}),
    "26dsp": ("stage26dsp/results", {"baseline": "old", **DEFAULT}),
    "26npu": ("stage26npu/relocate", DEFAULT),
}


def expected(name, programs):
    archive, slots = CASES[name]
    return bind(REVISION, archive, slots, programs)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field: {key}")
        result[key] = value
    return result


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def verify(directory, programs):
    previous = verify19(directory / "current", programs)["reports"]
    reports = {}
    for name in CASES:
        data = (directory / (name + ".json")).read_bytes()
        actual = canonical(json.loads(data, object_pairs_hook=unique))
        if actual != canonical(expected(name, programs)):
            raise ValueError(f"{name}: integrated result differs from the archive")
        reports[name] = sha256(actual).hexdigest()
    return {"programs": programs, "stage19": previous, "integrated": reports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    for kind in ("old", "default", "types", "orc", "both"):
        parser.add_argument("--" + kind, type=Path, required=True)
    options = vars(parser.parse_args())
    directory = options.pop("directory")
    binaries = {key: sha256(path.read_bytes()).hexdigest() for key, path in options.items()}
    print(json.dumps(verify(directory, binaries), sort_keys=True, indent=2))
