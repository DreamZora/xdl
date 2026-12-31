"""Exercise real compile failures and exact first differences of runnable variants."""
import json
import subprocess
from pathlib import Path

from ..holdout import original
from ..stage78lang.replay import call, require
from . import HERE, unpack
from .checked import roots, source

SOURCES = {"Select": original(Path(__file__).resolve().parents[1] / "stage46b") / "Select.xdl", "Decode": HERE/"Decode.xdl"}


def negatives(work: Path, compiler, checked=None, coding="std.coding"):
    for src in SOURCES.values():
        (work/src.name).write_text(source(src, checked, coding))
    cases = (("Select", "N=0"), ("Select", "W=0"), ("Select", "N=17"),
             ("Decode", "N=0"), ("Decode", "N=65"))
    errors = {}
    root = compiler.parent/"stdlib"
    for name, param in cases:
        code = "E_PARAM" if param.endswith("=0") else "E_CONSTRAINT"
        err = call(work, compiler, name+".xdl", *roots(compiler, checked), "-P", param,
                   "--emit", "signature", fails=True)
        require(code in err and name+".xdl:" in err and "(end column" in err, err)
        if code == "E_CONSTRAINT":
            require(name+".pick" in err, err)
        errors[name+"/"+param] = err.replace(str(root), "stdlib")
        if checked:
            errors[name+"/"+param] = errors[name+"/"+param].replace(str(checked), "library")
    return errors


def mutate(work, compiler, orc, case, reverse, checked=None, coding="std.coding"):
    path = work/SOURCES[case.name].name
    canonical = source(SOURCES[case.name], checked, coding)
    args = [path.name, *roots(compiler, checked)]
    for key, value in case.params.items():
        args += ["-P", f"{key}={value}"]
    if case.w:
        old = "words = words"
        new = "words = cat(slice(words, 1, 0), cat(slice(words, 3, 2), slice(words, 5, 4)))"
        data = "110010"
    else:
        old = "drive one_hot = pick.one_hot"
        new = ("drive one_hot = cat(bit_at(pick.one_hot, 0), "
               "cat(bit_at(pick.one_hot, 1), bit_at(pick.one_hot, 2)))")
        data = ""
    if not reverse:
        old, new = "drive valid = pick.valid", "drive valid = 1"
    require(canonical.count(old) == 1, old)
    # A matching middle word precedes the asymmetrical witnesses.
    stimulus = [data+i for i in ("01", "00", "10", "11")]
    rows = [dict(inputs=unpack(case.inputs, b), expect=unpack(case.outputs, case.expect(b)))
            for b in stimulus]
    (work/"fault.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    if reverse:
        pin = next(iter(case.outputs))
        want, got = (row["expect"][pin] for row in rows[1:3])
        first = 2
    else:
        first, pin, want, got = 4, "valid", 0, 1
    marker = f"E_MISMATCH: sample {first} phase=after signal={pin} expected={want} actual={got} "
    for engine, exe in (("interpreter", compiler), ("orc", orc)):
        cmd = [exe, *args, "--engine", engine, "--sim", "fault.jsonl"]
        path.write_text(canonical.replace(old, new))
        # CLI may already have delivered the correct prefix before the failure.
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=20)
        require(result.returncode == 1 and marker in result.stderr and path.name+":" in result.stderr,
                (result.stdout, result.stderr))
        for i, line in enumerate(result.stdout.splitlines(), 1):
            require(i < first and json.loads(line) == dict(sample=i, before=None, after=rows[i-1]["expect"]),
                    line)
        path.write_text(canonical)
        output = [json.loads(line) for line in call(work, *cmd).splitlines()]
        require(output.pop() == dict(status="ok", samples=4, checked=4, engine=engine) and
                [r["after"] for r in output] == [r["expect"] for r in rows], "failed restore")
    return marker.strip()
