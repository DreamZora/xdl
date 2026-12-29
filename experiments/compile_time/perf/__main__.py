"""Compare the complete edit sequence to clean builds, locks, maps and the byte oracle."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...stage78lang import require
from ...stage93.increment.replay import ALL, TARGETS, experiment
from . import LEAF, TOP, cases
from .budget import check_boundary


def diagnostic(edit, d, modern):
    main = d["primary"]
    override = edit["name"] == "override"
    instance = "array.unit$gen$" + ("0" if override else "1")
    value = edit["params"]["N"] + int(not override)
    require(main["file"] == LEAF and d["instance"] == instance, d)
    line = edit["files"][LEAF].splitlines()[main["line"]-1]
    token = line[main["column"]-1:main["end_column"]-1]
    if override:
        require(d["code"] == "E_PARAM" and "DELTA" in d["message"] and
                token == ("DELTA" if modern else "slot"), d)
    else:
        require(d["code"] == "E_DIV" and token == "/" and d["params"] == {"N": value}
                and f"{value} / 4" in d["message"], d)
        if modern:
            moved = int(edit["name"] == "shift_fault")
            calls = (f"partition(value={value}, stride=4) called at {6+moved}:16",
                     f"groups(quantity={value}) called at {1+moved}:48")
            require(all(site in d["message"] for site in calls), d)
    require("array.xdl:8:18" in d["message"], d)


def checked(compiler, modern):
    edits = list(cases(modern))
    records = experiment(compiler, edits, ALL, 1)
    artifacts = {}
    with TemporaryDirectory() as temp:
        work = Path(temp)
        for edit in edits:
            phase = edit["name"]
            r = records[phase]
            del r["warm"], r["cold"]
            if "error" in edit:
                diagnostic(edit, r["diagnostic"], modern)
                require(not r["lock"]["published"], r)
                continue
            require((r["children"], r["register_bits"], r["definitions"]) == (64, 512, 5), r)
            require(r["plan_reused"] == (phase in ("repeat", "repair")), r)
            if phase in ("open", "parameter", "round_down"):
                for name, text in edit["files"].items():
                    (work / name).write_text(text)
                for fmt in TARGETS:
                    cmd = [compiler, TOP, "--lib", LEAF, "-P", f'N={edit["params"]["N"]}',
                           "--no-source-comments", "--emit", fmt]
                    out = subprocess.check_output(cmd, cwd=work, timeout=30)
                    require(out and b"cell $div" not in out and b"cell $mod" not in out, cmd)
                    artifacts[phase, fmt] = out
    first, moved = (records[key]["diagnostic"]["primary"] for key in ("bad_divisor", "shift_fault"))
    require(moved == dict(first, line=first["line"]+1), "stale error after shifting function")
    return records, artifacts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("candidate", type=Path)
    args = p.parse_args()
    programs = [args.base.resolve(strict=True), args.candidate.resolve(strict=True)]
    old, reference = checked(programs[0], False)
    same, original = checked(programs[1], False)
    new, direct = checked(programs[1], True)
    require(old == same, "compiler changed old diagnostics, reuse or outputs")
    require(reference == original == direct, "raw hardware changed without source comments")
    result = dict(original=old, direct=new, compared=len(reference), budget=check_boundary(programs[1]))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
