"""Run from the frozen source checkout after the two kits and F45 checks."""
import argparse
import gzip
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..stage72 import digest, encode, require
from ..stage77.__main__ import package
from ..stage82 import ARCHIVES
from ..stage82t1.global_clocks import collect as clocks
from ..stage83build import read
from ..stage83edge.__main__ import collect as edges
from . import ERRORS, PHYSICAL, ROOT, check


def failures(executables):
    records = {}
    for rev in ERRORS:
        with TemporaryDirectory() as tmp:
            sources = {}
            for name in ("PatchTop.xdl", "PatchBank.xdl", "PatchFlow.xdl"):
                path = "experiments/stage82patch/initial/"+name
                raw = subprocess.check_output(["git", "show", rev+":"+path], cwd=ROOT)
                sources[name] = digest(raw)
                (Path(tmp)/name).write_bytes(raw)
            for binary in executables:
                proc = subprocess.run([binary, "PatchTop.xdl", "--lib", "PatchBank.xdl", "--lib",
                                       "PatchFlow.xdl", "--emit", "ir"], cwd=tmp, env={},
                                      capture_output=True, timeout=15)
                record = dict(sources=sources, exit=proc.returncode, stdout=proc.stdout.decode(),
                              stderr=proc.stderr.decode())
                require(records.setdefault(rev, record) == record, "author diagnostic changed")
    return records


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "rc1", "libs", "bundle", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    work = args.out.resolve()
    work.mkdir(parents=True)
    build, rc1 = args.build.resolve(), args.rc1.resolve()
    receipt = read(build/"results.json")
    meta = package(build/"one")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip()
    require(package(rc1) == receipt["baseline"] and meta == package(build/"two")
            and meta["commit"] == head, "wrong source or kits")
    old = rc1/"dist/kit/xdl"
    exe, jit = build/"one/dist/kit/xdl", build/"one/jit/release/xdl"
    data = dict(package=meta, errors=failures((old, exe)))
    with TemporaryDirectory() as tmp:
        data["edge"] = edges(old, exe, Path(tmp))
    audit = work/"audit"
    subprocess.run([sys.executable, "-m", "experiments.stage82audit", "--compiler", exe, "--orc", jit,
                    "--out", audit, "--libs", args.libs.resolve(), "--bundle", args.bundle.resolve()],
                   cwd=ROOT.parent, check=True)
    data["summary"] = read(audit/"summary.json")
    data["projects"] = {name: read(audit/"accept"/(name+".json" if name in ("editor", "systems")
                                                  else name+"/results.json")) for name in ARCHIVES}
    data["timing"] = {k: read(audit/k/"results.json") for k in PHYSICAL}
    data["clocks"] = clocks(audit/"t1")
    summary = check(data, receipt)
    require(package(build/"one") == meta and digest(jit.read_bytes()) == summary["orc"],
            "program changed")
    (work/"reports.json.gz").write_bytes(gzip.compress(encode(data), mtime=0))
    (work/"summary.json").write_bytes(encode(summary))
    print("Matched two historical errors, 176 map cases, six projects and three timing flows")


if __name__ == "__main__":
    main()
