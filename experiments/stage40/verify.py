"""Compare four release builds and their integration reports in a fresh workspace."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BUILDS = ("default", "forward", "word", "combined")
FORMATS = ("sv", "v", "rtlil", "gates")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def compare_storage(reports, compilers):
    default = reports["default"]
    if (default["quick"] or default["targets"] != list(FORMATS)
            or default["samples"] != 12621 or default["faults"] != 8
            or len(default["designs"]) != 74 or len(set(compilers.values())) != 4):
        raise ValueError("expected full 8b runs from four distinct builds")
    masked = {f"read_new_W{w}_D{d}" for w in (1, 8, 17) for d in (1, 3, 5, 8, 9)}
    if not (masked | {"collision", "mask"}) <= default["designs"].keys():
        raise ValueError("missing read_new or fault cases")
    changed = {}
    for build in BUILDS:
        expected = deepcopy(default)
        expected["compiler"] = compilers[build]
        if build in ("word", "combined"):
            expected["rtlil_forwarding"] = True
        counts = dict.fromkeys(FORMATS, 0)
        for name, design in expected["designs"].items():
            for fmt in FORMATS:
                baseline = design["hardware"][fmt]
                if fmt in ("sv", "v") and name in masked | {"collision"}:
                    source = "forward"
                elif fmt == "rtlil" and name in masked | {"collision", "mask"}:
                    source = "word"
                else:
                    continue
                if build in (source, "combined"):
                    actual = reports[source]["designs"][name]["hardware"][fmt]
                    if actual["sha256"] == baseline["sha256"]:
                        raise ValueError(f"expected changed {source} {name} {fmt}")
                    design["hardware"][fmt] = actual
                    counts[fmt] += 1
        if reports[build] != expected:
            raise ValueError(f"unexpected change in {build} 8b report")
        changed[build] = counts
    return changed


def compare_systems(paths, compilers):
    bindings = {
        "36c": ("inputs", dict(xumi=compilers["default"])),
        "39a": ("inputs", dict(xumi=compilers["default"], candidate=compilers["word"],
                                reference=digest(paths["36c"]))),
        "39c": ("tools", dict(default=compilers["default"], rtl=compilers["forward"],
                              word=compilers["word"])),
        "40a": ("tools", dict(xumi=compilers["default"])),
        "40b": ("tools", dict(xumi=compilers["default"])),
    }
    for stage, (field, updates) in bindings.items():
        path = paths[stage]
        expected = json.loads((HERE.parent / ("stage" + stage) / path.name).read_text())
        expected[field].update(updates)
        if json.loads(path.read_text()) != expected:
            raise ValueError(f"changed stage {stage} results")
    return {stage: digest(path) for stage, path in paths.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="release directories and 8b storage reports")
    for stage in ("36c", "39a", "39c", "40a", "40b"):
        parser.add_argument("--stage" + stage, type=Path, required=True, help="fresh run directory")
    args = parser.parse_args()
    paths = {key[5:]: path / ("report.json" if key == "stage40a" else "results.json")
             for key, path in vars(args).items() if key.startswith("stage")}
    compilers = {b: digest(args.root / b / "release/xumi") for b in BUILDS}
    storage = {b: args.root / (b + "-storage.json") for b in BUILDS}
    changes = compare_storage({b: json.loads(f.read_text()) for b, f in storage.items()}, compilers)
    results = dict(compilers=compilers, storage={b: digest(f) for b, f in storage.items()},
                   changed=changes, systems=compare_systems(paths, compilers))
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
