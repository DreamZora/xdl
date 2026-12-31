"""Allow a new compiler identity only after checking all three recorded identities."""
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def compare(exe, work):
    actual = sha256(exe.read_bytes()).hexdigest()
    for name, key in (("bind", "compiler"), ("local", "xumi_sha256"), ("other", "compiler_sha256")):
        baseline = HERE.parent / ("stage54" + name) / "results.json"
        result = json.loads((work / (name + ".json")).read_bytes())
        reference = json.loads(baseline.read_bytes())
        observed = result["tools"] if name == "local" else result
        previous = reference["tools"] if name == "local" else reference
        if observed[key] != actual:
            raise ValueError(f"compiler mismatch in {name}: {observed[key]} != {actual}")
        if previous[key] != actual:
            print(f"{name} compiler changed from {previous[key]} to {actual}")
            previous[key] = actual
        if reference != result:
            raise ValueError(f"replay differs: compare {work}/{name}.json with {baseline}")
    print("Same Xumi binary for both independent projects and the register control")


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
