"""Bind the system runs to the same clean source and actual release artifacts."""
import argparse
import gzip
from pathlib import Path
import shutil
import subprocess

from ..stage72 import digest, encode, require
from ..stage77.__main__ import package
from . import ARCHIVE, audit, fpga, mcu, read


def identities(work):
    labels = ("one", "two", "rc1", "preview")
    require(len({(work/k).resolve(strict=True) for k in labels}) == len(labels), "duplicate installation")
    kits = {k: package(work/k) for k in labels}
    meta = kits["one"]
    old = read(ARCHIVE/"unified.json")
    require(kits["two"] == meta and kits["rc1"] == old["package"] and kits["preview"] == old["baseline"],
            "different builds or history")
    rev = subprocess.check_output(["git", "-C", work/"src", "rev-parse", "HEAD"], text=True).strip()
    require(meta["commit"] == rev and meta["version"] == "1.0.0-rc.2"
            and meta["channel"] == "release-candidate", "RC2 revision")
    require((work/"f45.json").read_bytes() == (work/"one/f45.json").read_bytes() ==
            (work/"two/f45.json").read_bytes(), "different F45 receipts")
    return kits


def archive(work, meta):
    out = work/"evidence"
    out.mkdir()
    for path in ("identity.json", "f45.json", "scale.json", "language/results.json",
                 "edits/results.json", "prior/results.json", "timing/stage69/results.json",
                 "timing/stage69multi/results.json", "banked/results.json", "forward/results.json",
                 "matrix/results.json", "npu/results.json"):
        (out/path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work/path, out/path)
    for name in ("mcu", "npu", "fpga"):
        directory = work/"src/experiments"/("stage72"+name)
        scripts = {p.name: digest(p.read_bytes()) for p in directory.glob("*.py")}
        record = read(work/name/"results.json")
        if name == "fpga":
            require(record["harness"] == scripts and
                    read(work/"fpga/invocation.json")["harness_git"] == meta["commit"], "FPGA runner")
        else:
            require(record["runner"] == scripts, name+" runner")
    files = read(ARCHIVE.parents[1]/"stage72npu/rc.json")["evidence"]
    logs = {name: (work/"npu"/name).read_text() for name in files}
    (out/"npu/raw.json.gz").write_bytes(gzip.compress(encode(logs), mtime=0))
    mcu.save(work/"mcu", out/"mcu", meta["compiler"])
    fpga.pack(work/"fpga", out/"fpga")
    joined = audit(out)
    (out/"joint.json").write_bytes(encode(joined))
    print(out/"joint.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "identity", "archive", "audit"))
    parser.add_argument("work", type=Path)
    args = parser.parse_args()
    work = args.work.resolve(strict=True)
    if args.action == "audit":
        expected = read(work/"joint.json")
        require(audit(work) == expected, "report set changed")
        print("Verified", expected["package"]["commit"], len(expected["reports"]), "reports")
        return
    kits = identities(work)
    if args.action == "init":
        from ..stage83build.__main__ import pair
        pair(work/"one", work/"two", work/"rc1", kits["one"]["commit"], quick=True)
        with (work/"identity.json").open("xb") as f:
            f.write(encode(kits))
        return
    require(kits == read(work/"identity.json"), "installation changed")
    if args.action == "archive":
        archive(work, kits["one"])
    else:
        print(kits["one"]["compiler"])


if __name__ == "__main__":
    main()
