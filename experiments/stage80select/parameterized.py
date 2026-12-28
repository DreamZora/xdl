"""Check the parameterized directory library without editing the RC2 kit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage78lang.replay import call, digest, fingerprint, require
from . import CASES, HERE, Case
from .__main__ import FORMATS, component, faults, identify, tools
from .checked import LIBRARY, roots, source
from .faults import SOURCES

ALL = (*CASES, *(Case(n, 5) for n in range(1, 17)),
       *(Case(n) for n in range(1, 65) if Case(n) not in CASES))


def files(library=LIBRARY):
    return {path.name: digest(path) for path in (library/"checked").glob("*.xdl")}


def imports(compiler, library):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work/"Decode.xdl").write_text(source(SOURCES["Decode"], library))
        (work/"Private.xdl").write_text("""import checked.select as C
module Private(in idx: uint[2], out ok: bit) {
    inst probe = C.IndexValid(index = idx)
    drive ok = probe.valid
}
""")
        errors = {}
        for label, paths, issue in (("missing-user", roots(compiler, False), "checked.select"),
                                    ("missing-std", ["--library-root", library], "std.coding"),
                                    ("private", roots(compiler, library), "IndexValid")):
            entry = "Private.xdl" if label == "private" else "Decode.xdl"
            code = "E_VISIBILITY" if label == "private" else "E_IMPORT"
            message = call(work, compiler, entry, *paths, "--emit", "signature", fails=True)
            require(code in message and issue in message, message)
            errors[label] = message.replace(str(library), "library").replace(
                str(compiler.parent/"stdlib"), "stdlib")
        return errors


def verify(case, row, base, guard):
    for key in ("known", "rows", "invalid", "vectors", "orc", "interpreter"):
        require(row[key] == base[key], (case.key, key))
    if case.w == 65:
        require("hardware" not in row and "events" not in row, "wrong wide coverage")
        return
    require(not row["events"]["lost"], (case.key, row["events"]))
    if guard:
        require(row["events"]["trace"] == guard["events"]["trace"], case.key)
    require(row["hardware"].keys() == FORMATS.keys(), case.key)
    for fmt, hw in row["hardware"].items():
        require(hw["cost"]["flops"] == 0, (case.key, fmt))
        for phase in ("pre", "post"):
            require(not hw[phase]["lost"] and hw[phase]["trace"] == row["events"]["trace"],
                    (case.key, fmt, phase))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--dual", action="store_true", help="test the complemented comparator")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        library = LIBRARY
        if args.dual:
            library = Path(tmp)
            shutil.copytree(LIBRARY/"checked", library/"checked")
            shutil.copyfile(LIBRARY/"dual/IndexValid.xdl", library/"checked/IndexValid.xdl")
        run_all(args, library)


def run_all(args, library):
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    base, guard = [json.loads((HERE/name).read_bytes()) for name in ("results.json", "guard.json")]
    report = dict(identity=identify(compiler, orc), library=files(library), tools=tools(), cases={}, original={})
    require(report["identity"] == base["identity"] == guard["identity"], "different RC2")
    report["imports"] = imports(compiler, library)
    faults(report, compiler, orc, checked=library)
    require(report["faults"] == base["faults"], "first failure changed")

    frozen = json.loads(gzip.decompress((LIBRARY/"results.json.gz").read_bytes())) if args.dual else None

    def run(case):
        if frozen:
            original = frozen["original"][case.key]
        else:
            with TemporaryDirectory() as tmp:
                original = component(Path(tmp), compiler, orc, case)
        if case.key in base["cases"]:
            require(original == base["cases"][case.key], (case.key, "baseline changed"))
        with TemporaryDirectory() as tmp:
            row = component(Path(tmp), compiler, orc, case, checked=library)
        verify(case, row, original, guard["cases"].get(case.key))
        return original, row

    with ThreadPoolExecutor(args.jobs) as pool:
        for case, (original, row) in zip(ALL, pool.map(run, ALL), strict=True):
            report["cases"][case.key] = row
            if not frozen:
                report["original"][case.key] = original
    if frozen:
        report["reference"] = fingerprint(frozen)
        del report["original"]
    require(report["identity"] == identify(compiler, orc) and report["library"] == files(library), "source drift")
    data = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    args.out.write_bytes(gzip.compress(data, mtime=0))
    print(len(ALL), "configurations", fingerprint(report))


if __name__ == "__main__":
    main()
