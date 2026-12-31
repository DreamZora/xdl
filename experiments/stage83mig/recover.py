"""Reconcile a serial 46h replay with the other complete, independently verified RC2 records."""
import argparse
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage75 import recheck
from . import identify_all, library, read
from .audit import audit

FAILURE = "RuntimeError: Products_A65_B65/group: Command '('vvp', 'sim')' timed out after 150 seconds"


def retain(first, serial, stamps):
    log = first / "stage46h.log"
    require(log.read_text().splitlines()[-1] == FAILURE and not (first / "stage46h.json").exists(),
            "expected first 65×65 simulation timeout without a successful report")
    files = {key: first / ("stage62flow/results.json" if key == "stage62flow" else key + ".json")
             for key in recheck.ALL}
    files["stage46h"] = serial
    for key, path in files.items():
        library.verify(key, path, stamps)
    return files, dict(initial=FAILURE, log=digest(log), suites={k: digest(v) for k, v in files.items()})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("preview", "rc1", "candidate", "first", "serial", "build", "out"):
        cli.add_argument("--" + name, required=True, type=Path)
    cli.add_argument("--revision", required=True)
    args = cli.parse_args()
    first = args.first.resolve(strict=True)
    work = args.candidate.resolve(strict=True)
    compiler = work / "dist/kit/xdl"
    orc = work / "jit/release/xdl"
    old = args.rc1.resolve(strict=True)
    programs = dict(baseline=old, compiler=compiler, orc=orc)
    sources = (args.preview.resolve(strict=True), old, compiler, orc, args.revision)
    identity = identify_all(*sources)
    stamps = library.tools(programs)
    serial = args.serial.resolve(strict=True)
    out = args.out.resolve()
    require(not any(out.is_relative_to(root) for root in (first, work, old.parent, sources[0].parent)),
            "use a new directory outside all inputs")
    out.mkdir(parents=True)
    retained, refusal = retain(first / "stdlib", serial, stamps)
    results = {name: read(first / (name + ".json")) for name in
               ("migration", "editor", "mask", "cross", "numeric", "points")}
    results["identity"] = identity
    results["library"] = library.full(programs, out / "stdlib", 2, retained=retained)
    require(identity == identify_all(*sources) and audit(results, args.build) == stamps,
            "changed installation or missing evidence")
    (out / "timeout.json").write_bytes(encoded(refusal))
    (out / "results.json").write_bytes(encoded(results))
    print("One serial retry, 13 retained suites and all remaining contracts verified", identity["package"])


if __name__ == "__main__":
    main()
