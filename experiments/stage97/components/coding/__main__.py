"""Check both stages of a shared halfword read and a priority encoder client."""
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ....stage13.cases import Case
from ....stage78lang import require
from ....stage80second import cases
from .. import HERE, LIB, compile_xumi
from ..projects import project
from ..select import options


def interrupt():
    rows = []
    for pending, enabled in product(range(32), repeat=2):
        active = [i for i in range(5) if pending & enabled & (1 << i)]
        answer = dict(valid=int(bool(active)), multiple=int(len(active) > 1),
                      choice=active[0] if active else 0, grant=1 << active[0] if active else 0)
        rows.append((dict(pending=pending, enabled=enabled), answer))
    return Case("priority", {}, dict(pending=5, enabled=5),
                dict(valid=1, multiple=1, choice=3, grant=5), rows)


def run(compiler, jit, key, lib):
    report = {}
    lane = next(c for c, _ in cases() if c.name == "Lane32")
    for case in [lane, interrupt()]:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            file = case.name + ".xum"
            original = (HERE / "coding" / file).read_text()
            entry = lib
            if case == lane:
                original = original.replace("import trial.coding", f"import {key}.coding")
                source, mutant, expected = ("index = slice(offset, 0, 0)", "index = slice(offset, 1, 1)",
                                            "E_MISMATCH: sample 82 phase=after signal=load expected=0 actual=1")
            else:
                entry = LIB
                source, mutant = "req = pending & enabled", "req = pending"
                expected = "E_MISMATCH: sample 33 phase=after signal=valid expected=0 actual=1"
            out = project(work, compiler, jit, case, original, entry)
            require(source in original, file)
            cmd = [compiler, file, "--library-root", entry, "--sim", "vectors.jsonl"]
            (work / file).write_text(original.replace(source, mutant))
            diag = compile_xumi(work, *cmd, error="E_MISMATCH")
            require(expected in diag, diag)
            (work / file).write_text(original)
            ok = json.loads(compile_xumi(work, *cmd).splitlines()[-1])
            require(ok["checked"] == len(case.vectors), ok)
            out["fault"] = diag.split("E_MISMATCH: ")[1].strip()
            report[case.name] = out
    return report


if __name__ == "__main__":
    print(json.dumps(run(*options()), indent=2, sort_keys=True))
