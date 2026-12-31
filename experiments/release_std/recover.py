"""Reconcile the specific first VVP failure with fresh, full 65×65 coverage."""
import argparse
from pathlib import Path
from unittest.mock import patch

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage75 import fingerprint
from ..stage83mig import audit, library, read
from ..stage83mig.recover import retain
from . import digest
from .__main__ import verify
from .archive import BUILD, review
from .full import BASE, VERSION


def reconcile(programs, first, serial, out):
    out.mkdir(parents=True)
    compiler = programs["compiler"]
    expected = read(BUILD)["programs"]
    stamps = library.tools(programs)
    require(stamps == dict(baseline=BASE, compiler=expected["static"], orc=expected["orc"]),
            "wrong installed programs")
    result = dict(boundaries=verify(compiler, compiler.parent))
    with patch.object(library, "RC2", VERSION):
        previous, failure = retain(first / "stdlib", serial, stamps)
        result["library"] = library.full(programs, out / "stdlib", 2, retained=previous)

    # No substitute runs for other groups. Check the four actual cross-feature
    # reports and all four arithmetic reports against the same original oracles.
    cross = audit.cross(stamps)
    for name, known in cross["reports"].items():
        require(digest(first / "cross" / name / "results.json") == known["actual"], name)
    result["cross"] = cross
    widths = {}
    for suite in library.WIDTH:
        ref = library.reference(suite, stamps)
        require(fingerprint(read(first / "width" / suite / "results.json")) == ref["actual"], suite)
        widths[suite] = ref
    result["numeric"] = widths
    require(review(result) == stamps == library.tools(programs), "program changed")
    (out / "results.json").write_bytes(encoded(result))
    (out / "timeout.json").write_bytes(encoded(failure))
    print("Validated all 14 suites and matching release programs", stamps)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "baseline", "first", "serial", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    opts = cli.parse_args()
    programs = {key: getattr(opts, key).resolve(strict=True) for key in ("compiler", "orc", "baseline")}
    reconcile(programs, opts.first.resolve(strict=True), opts.serial.resolve(strict=True), opts.out.resolve())
