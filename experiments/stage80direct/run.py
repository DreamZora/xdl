"""Run the 87 original parameter cases using only the replacement library root."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xdl_tools.coverage import require, unique
from ..stage75 import check_catalog
from ..stage78lang.replay import call, digest, fingerprint
from ..stage80select.__main__ import component, faults, identify, tools
from ..stage80select.parameterized import ALL, LIBRARY, verify
from . import HERE, prepare_snapshot


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()), object_pairs_hook=unique)


def audit(report):
    old = read(LIBRARY / "results.json.gz")
    dual = read(LIBRARY / "dual/results.json.gz")
    require(report["identity"] == old["identity"] == dual["identity"], "wrong kit")
    require(report["reference"] == fingerprint(dual), "different reference")
    require(report["tools"] == dual["tools"], "tool drift")
    require(len(report["signatures"]) == 45 and fingerprint(report["signatures"]) ==
            "0006943ae25a2ad1e7e3caf0c4029ff5a0443cffc9ce160fd375f383fa960000", "signatures")
    with TemporaryDirectory() as tmp:
        expected = prepare_snapshot(HERE.parents[1] / "stdlib", Path(tmp) / "stdlib")
    require(report["sources"] == expected, "wrong library")
    require(report["faults"] == dual["faults"] and set(report["errors"]) == set(dual["errors"]),
            "fault coverage")
    for param, error in report["errors"].items():
        require(("E_PARAM" if param.endswith("=0") else "E_CONSTRAINT") in error, param)
    require("E_VISIBILITY" in report["private"] and "XIndexValid" in report["private"], "privacy")
    require(set(report["cases"]) == {case.key for case in ALL}, "missing case")
    extra = []
    rows = 0
    for case in ALL:
        key = case.key
        result = report["cases"][key]
        base, previous = old["original"][key], dual["cases"][key]
        verify(case, result, base, previous)
        require(result["source"] == base["source"] and
                result["max_node_width"] == base["max_node_width"], "source or width")
        if case.w == 65:
            continue
        rows += result["rows"]
        for fmt, hw in result["hardware"].items():
            require(set(hw["cost"]) == {"flops", "depth", "combinational"} and
                    all(type(v) is int and v >= 0 for v in hw["cost"].values()), "invalid cost")
            for name, ref in (("base", base), ("dual", previous)):
                for field, value in hw["cost"].items():
                    before = ref["hardware"][fmt]["cost"][field]
                    if value > before:
                        extra.append((name, key, fmt, field, before, value))
    return dict(cases=len(ALL), hardware_rows=rows, extra=extra)


def build(compiler, orc, jobs, work):
    report = dict(identity=identify(compiler, orc), tools=tools(),
                  reference=fingerprint(read(LIBRARY / "dual/results.json.gz")))
    candidate = Path(shutil.copy2(compiler, work))
    require(digest(candidate) == digest(compiler), "wrong compiler")
    lib = work / "stdlib"
    report["sources"] = prepare_snapshot(compiler.parent / "stdlib", lib)
    original = check_catalog(compiler, compiler.parent)
    report["signatures"] = check_catalog(candidate, work)
    require(report["signatures"] == original, "default signature changed")
    faults(report, candidate, orc)
    (work / "Private.xdl").write_text("""import std.coding as C
module Private(in idx: uint[2], out ok: bit) {
    inst probe = C.XIndexValid(index = idx)
    drive ok = probe.valid
}
""")
    error = call(work, candidate, "Private.xdl", "--library-root", lib, "--emit", "signature", fails=True)
    report["private"] = error.replace(str(lib), "stdlib")

    def run(case):
        with TemporaryDirectory() as tmp:
            return component(Path(tmp), candidate, orc, case)

    with ThreadPoolExecutor(jobs) as pool:
        report["cases"] = {case.key: row for case, row in zip(ALL, pool.map(run, ALL), strict=True)}
    require(report["sources"] == {str(p.relative_to(lib)): digest(p) for p in lib.rglob("*.xdl")},
            "candidate changed")
    require(report["identity"] == identify(compiler, orc), "modified kit")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("compiler", "orc", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = build(args.compiler.resolve(strict=True), args.orc.resolve(strict=True), args.jobs, Path(tmp))
    with args.out.open("xb") as file:
        file.write(gzip.compress(json.dumps(report, sort_keys=True, separators=(",", ":")).encode(), mtime=0))
    print(audit(report))
