"""Replay the F54 seal without changing the registered oracle."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ....stage78lang import word, require
from ....stage80validseal import judge
from .. import HERE, LIB, ROOT, compile_xumi
from ..select import NEW, outputs, options

SEAL = "bc7f2eec"
REGISTERED = "311df474"
FREEZE = "285609ab"
CHECKSUM = "49ea7b82068327520876268d3431d0bf150efc95c1964a30ba0b4283a99f4cba"
CASE = SimpleNamespace(name="Task", key="Task", inputs=judge.INPUTS, outputs=judge.OUTPUTS)


def verify_files(key, lib, compiler, jit):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)
    for a, b in [(SEAL, REGISTERED), (REGISTERED, FREEZE), (FREEZE, "a758e62c")]:
        git("merge-base", "--is-ancestor", a, b)
    git("diff", "--exit-code", SEAL, "--", judge.HERE.relative_to(ROOT))
    seal = (judge.HERE / "SHA256SUMS").read_bytes()
    require(sha256(seal).hexdigest() == CHECKSUM, "manifest mismatch")
    for line in seal.decode().splitlines():
        expected, name = line.split()
        require(sha256((judge.HERE / name).read_bytes()).hexdigest() == expected, name)
    manifest = lib / key / "coding.xum"
    files = {"coding.xum": manifest.read_bytes()}
    for path in (lib / key).glob("*.xum"):
        if ('from "' + path.name + '"') in manifest.read_text():
            files[path.name] = path.read_bytes()
    for name, data in files.items():
        if key == "trial" or name[:-4] in ("mux", "one_hot_decode", "index_valid"):
            original = (LIB / "trial" / name).relative_to(ROOT).with_suffix(".xdl")
            frozen = git("show", f"{FREEZE}:{original}")
            require(data == frozen.replace(b'.xdl"', b'.xum"'), name)
    return {name: sha256(data).hexdigest() for name, data in
            dict(files, compiler=compiler.read_bytes(), jit=jit.read_bytes()).items()}


def check_legacy(work, compiler, variant, text, lib, key):
    # Exercise the exact structural judge using only the pre-rename identifiers.
    files = work / "legacy"
    files.mkdir()
    name = "XMux" if variant == "select" else "XOneHotDecode"
    old = text.replace(f"import {key}.coding", "import std.coding as C").replace("coding." + NEW[name], "C." + name)
    path = files / "Task.xum"
    path.write_text(old)
    entries = ["library coding {"]
    for source, export, kind in [(NEW[name], name, "export"), ("index_valid", "index_valid", "private")]:
        code = (lib / key / (source + ".xum")).read_text()
        (files / (export + ".xdl")).write_text(code.replace("module " + source, "module " + export))
        entries.append(f'    {kind} {export} from "{export}.xdl"')
    # The sealed structural judge fixes these legacy filenames.
    catalog = files / "coding.xdl"
    catalog.write_text("\n".join([*entries, "}", ""]))
    judge.verify_structure([compiler, path, "--library", f"std.coding={catalog}"], old, variant, catalog)


def inspect(work, cmd, variant, key, lib, text):
    ir = json.loads(compile_xumi(work, *cmd, "--emit", "ir"))
    defs = ir.get("definitions", {"Task": ir})
    top = defs["Task"]
    for unit in defs.values():
        require(not unit.get("domains") and not unit.get("latch"), unit["module"])
    signature = json.loads(compile_xumi(work, *cmd, "--emit", "signature"))
    for group, pins in [("inputs", judge.INPUTS), ("outputs", judge.OUTPUTS)]:
        require({k: p["width"] for k, p in signature[group].items()} == pins, group)
    if variant == "explicit":
        require(not top.get("instances") and text == judge.BASE.read_text(), "changed explicit")
    else:
        check_legacy(work, cmd[0], variant, text, lib, key)
        pick = variant == "select"
        expected = "mux" if pick else "one_hot_decode"
        child = defs[top["instances"]["lookup"]["definition"]]
        require(child["parameters"] == (dict(N=6, W=6) if pick else dict(N=5)), child["parameters"])
        helper = defs[child["instances"]["check"]["definition"]]
        for name, unit in [(expected, child), ("index_valid", helper)]:
            require(Path(unit["source"]) == lib / key / (name + ".xum"), unit["source"])

        def ref(i):
            node = top["nodes"][i]
            require(node["op"] == "ref", node)
            return node["signal"]

        inputs = dict(words="sheet", index="glyph") if pick else dict(index="column")
        require({p: ref(i) for p, i in top["instances"]["lookup"]["inputs"].items()} == inputs, inputs)
        wires = dict(pattern="data_out", glyph_ok="valid") if pick else dict(cells="one_hot", cell_ok="valid")
        for wire, pin in wires.items():
            require(ref(top["signals"][wire]["bind"]) == "lookup." + pin, wire)
    return dict(lines=len(text.splitlines()), definitions=len(defs),
                nodes=sum(len(d["nodes"]) for d in defs.values()),
                widest=max(n["width"] for d in defs.values() for n in d["nodes"]))


def pattern(answer):
    def pin(info, width):
        return "".join(bit if ck == "1" else "x" for bit, ck in
                       zip(word(info["value"], width), word(info["known"], width)))
    return "".join(pin(answer[name], width) for name, width in judge.OUTPUTS.items())


def check(work, cmd, jit, variant, key, lib, rows, answers):
    path = Path(cmd[1])
    source = judge.BASE if variant == "explicit" else HERE / "hold" / variant / path.name
    text = source.read_text().replace("import trial.coding", f"import {key}.coding")
    path.write_text(text)
    result = inspect(work, cmd, variant, key, lib, text)
    costs = {}
    for fault, want in answers.items():
        path.write_text(text if fault == "normal" else judge.inject(text, fault))
        judge.software(cmd[0], jit, path, cmd[2:], rows, want)
        inputs = [("".join(row.values()).lower(), pattern(oracle))
                  for row, oracle in zip(rows, want, strict=True)]
        costs[fault] = outputs(work, cmd, CASE, inputs)
    path.write_text(text)
    judge.software(cmd[0], jit, path, cmd[2:], rows, answers["normal"])
    require(costs["normal"] == outputs(work, cmd, CASE, [
        ("".join(row.values()).lower(), pattern(a)) for row, a in zip(rows, answers["normal"], strict=True)
    ]), "unstable recovery")
    return dict(result, cost=costs)


def run(compiler, jit, key, lib):
    report = {"files": verify_files(key, lib, compiler, jit)}
    rows = list(judge.vectors())
    require(len(rows) == len({tuple(r.values()) for r in rows}) == 3645, "wrong vectors")
    require(sum("X" not in "".join(r.values()) for r in rows) == 256, "wrong known count")
    answers = {"normal": [judge.oracle(row) for row in rows]}
    differences = {}
    for fault in judge.FAULTS:
        answers[fault] = bad = [judge.oracle(row, fault) for row in rows]
        good = answers["normal"]
        if fault in judge.STUCK:
            changed = {pin for a, b in zip(good, bad, strict=True) for pin in judge.OUTPUTS if a[pin] != b[pin]}
            require(changed == {"store_en", "need_glyph" if fault.startswith("glyph") else "need_cell"}, fault)
        differences[fault] = [judge.first_difference(rows, good, bad, x) for x in (False, True)]
    report["differences"] = differences
    for variant in ("explicit", "select", "decode"):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = [compiler, work / "Task.xum"]
            if variant != "explicit":
                cmd.extend(["--library-root", lib])
            report[variant] = check(work, cmd, jit, variant, key, lib, rows, answers)
    return report


if __name__ == "__main__":
    print(json.dumps(run(*options()), sort_keys=True, indent=2))
