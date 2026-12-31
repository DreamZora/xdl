"""Host-side checks of independent logical memory contracts in an empty root."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from ...iteration.standalone import isolated_run, RUNTIME
from ...stage72 import require

HERE = Path(__file__).resolve().parent


def check(work, binary, static):
    copytree(HERE.parent / "lib", work / "lib")
    copytree(Path("stdlib/std"), work / "stdlib/std")
    run = isolated_run(work, binary, runtime=() if static else RUNTIME)
    for top in ("routing", "coefficients"):
        src = f"{top}.xum"
        contract = f"{top}.json"
        copyfile(HERE.parent / src, work / src)
        copyfile(HERE / contract, work / contract)
        flags = ("--library-root", "lib", "--library-root", "stdlib") if top == "routing" else ()
        base = ("memory", src, *flags)
        cmd = (*base, "--check", contract)
        inventory = json.loads(run(*base))
        require(inventory["format"] == "xumi-memory-v1", inventory)
        bank, = inventory["banks"]
        intent = json.loads((work / contract).read_text())
        require(bank["path"] == intent["banks"][0]["path"], bank)
        original = run(*cmd)
        passed = json.loads(original)
        require(passed == dict(format="xumi-memory-check-v1", top=top, scope="logical",
                               status="matched", checked=1, missing=[], uncovered=[], differences=[]), passed)
        if top == "routing":
            vectors = "routing.jsonl"
            copyfile(HERE.parent / vectors, work / vectors)
            leaf = work / "lib/trial/typed_table.xum"
            mutations = [
                (leaf, "read_new(", "read_old(", "read", 9),
                (leaf, "we, mask)", "we)", "write", 10),
                (work / src, "credit: sint[4]", "credit: uint[4]", "word", 8),
            ]
        else:
            mutations = [
                (work / src, "falling(clk)", "rising(clk)", "read", 13),
                (work / src, "high(cfg_rst)", "low(cfg_rst)", "write", 19),
                (work / src, "odd: sint[5], even: sint[5]", "even: sint[5], odd: sint[5]", "word", 18),
            ]
        for path, before, after, field, line in mutations:
            text = path.read_text()
            require(text.count(before) == 1, (path, before))
            path.write_text(text.replace(before, after))
            fault = json.loads(run(*cmd, status=2))
            diff, = fault["differences"]
            require(fault["status"] == "mismatch" and diff["field"] == field and diff["line"] == line
                    and diff["path"] == bank["path"] and diff["actual"] != diff["expected"], fault)
            path.write_text(text)
            require(run(*cmd) == original, (top, field))
        (work / contract).write_text(json.dumps(dict(intent, banks=[])))
        missing = json.loads(run(*cmd, status=3))
        require(missing["status"] == "incomplete" and missing["uncovered"] == [bank["path"]], missing)
        (work / contract).write_text(json.dumps(dict(intent, banks=intent["banks"] * 2)))
        run(*cmd, error="E_MEMORY_CONTRACT")
        copyfile(HERE / contract, work / contract)
        require(run(*cmd) == original, top)
        if top == "routing":
            rows = run(src, *flags, "--sim", vectors)
            require(json.loads(rows.splitlines()[-1])["checked"] == 6, rows)
        print(f"{bank['path']}: matched, {len(mutations)} faults, incomplete, duplicate, recovered")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static", action="store_true")
    options = parser.parse_args()
    with TemporaryDirectory() as out:
        check(Path(out), options.compiler.resolve(strict=True), options.static)
