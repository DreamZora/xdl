"""Wrap the five stage 17 designs in user-authored source libraries, with no --lib."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

from ..stage7d.measure import digest
from ..stage17 import SAMPLES, TARGETS
from ..stage17.__main__ import compare
from ..stage17.check import project
from .__main__ import ROOT


def wrap(work, top, case):
    # The fixture has one module per file. Use the independently specified graph
    # to decide visibility, not the compiler's resolution of the new project.
    public = {key.split("$")[0] for key in case.graph[top].values()}
    members = []
    for file in sorted(work.glob("*.xdl")):
        if file.stem == top:
            continue
        name = re.search(r"^module\s+(\w+)", file.read_text(), re.M)[1]
        visibility = "export" if name in public else "private"
        members.append(f'    {visibility} {name} from "{file.name}"')
    catalog = work / "design.xdl"
    catalog.write_text("library Design {\n" + "\n".join(members) + "\n}\n")
    path = work / (top + ".xdl")
    text, count = re.subn(r"(\binst\s+\w+\s*=\s*)(\w+)", r"\1Design.\2", path.read_text())
    if count != len(case.graph[top]):
        raise ValueError(f"{top}: review changed top instance list")
    path.write_text('import Design from "design.xdl"\n' + text)

    def qualify(key):
        return key if key == top else "Design$$" + key

    case.graph = {qualify(key): {inst: qualify(child) for inst, child in children.items()}
                  for key, children in case.graph.items()}
    return dict(public=len(public), private=len(members) - len(public))


def run(compiler):
    baseline = json.loads((ROOT / "narrow_fix/current17.json").read_bytes())["trial"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {top: pool.submit(project, compiler, top, True, 4, package=wrap)
                 for top in reversed(SAMPLES)}
        wrapped = {top: job.result() for top, job in tasks.items()}
    check(baseline, wrapped)
    return dict(compiler=digest(compiler), projects=wrapped)


def check(baseline, wrapped):
    compare(baseline, wrapped, migrated=True)
    for top, data in wrapped.items():
        for target in TARGETS:
            old = baseline[top]["hardware"][target]
            new = data["hardware"][target]
            if old["cells"] != new["cells"]:
                raise ValueError(f"{top}/{target}: changed synthesis counts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.compiler.resolve(strict=True))
    with args.json.open("x") as output:
        output.write(json.dumps(result, sort_keys=True, indent=2) + "\n")
