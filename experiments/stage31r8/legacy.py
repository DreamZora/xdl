"""Reproduce the two pre-31b failures with an isolated 0c6e7f3 tools directory."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def run(root, compiler):
    sys.path.insert(0, str(root))
    from xumi_tools import project
    from .fixtures import TABLE, require, workspace

    require(Path(project.__file__).resolve().is_relative_to(root), project.__file__)
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for mode in ("off", "handoff"):
            path = workspace.materialize(work, mode, False)
            manifest = work / f"machine-{mode}.toml"
            for label, code in (("missing", "E_IMAGE"), ("declared", "E_MANIFEST")):
                if label == "declared":
                    manifest.write_text(manifest.read_text() + TABLE)
                try:
                    project.build(path, compiler, events=True, write_lock=True)
                except project.ProjectError as exc:
                    require(exc.code == code and not path.with_suffix(".lock").exists(), exc)
                    item = dict(code=exc.code)
                    if label == "missing":
                        diag = exc.context["diagnostic"]
                        require(diag["instance"] == "DmaSoc.boot" and "CODE" in str(exc), diag)
                        item.update(instance=diag["instance"], unit=exc.context["unit"])
                    else:
                        require("images" in str(exc), exc)
                    results[f"{mode}/{label}"] = item
                else:
                    raise ValueError(f"unexpectedly accepted {mode}/{label}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.tools.resolve(strict=True), args.compiler.resolve(strict=True)),
                     sort_keys=True, indent=2))
