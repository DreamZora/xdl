"""Cross-check the identities and mandatory suites of separate full-run reports."""
import argparse
import json
from pathlib import Path

from ..stage72 import digest, encode, require, verify


def package(work):
    dist = work / "dist"
    meta = json.loads((dist / "report.json").read_bytes())
    files = verify((dist / "xdl-linux-x86_64.tar.gz").read_bytes(), meta["sha256"])
    release = json.loads(files["release.json"])
    require(all(release[k] == meta[k] for k in ("commit", "channel", "version")), "kit identity")
    require(len(files) == meta["files"], "kit size")
    root = dist / "kit"
    require(set(files) == {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()},
            "installed files")
    for k, data in files.items():
        path = root / k
        require(not path.is_symlink() and path.read_bytes() == data, k)
    cross = json.loads((work / "f45.json").read_bytes())
    require(cross["kit"] == meta["trial"] == release["trial_sha256"] ==
            digest((dist / "trial.tar.gz").read_bytes()), "trial kit")
    require(cross["commit"] == meta["commit"] and
            cross["binaries"] == dict(static=digest(files["xdl"]),
                                      default=digest((work / "default/release/xdl").read_bytes()),
                                      orc=digest((work / "jit/release/xdl").read_bytes()))
            and meta["compiler"] == cross["binaries"]["static"], "F45")
    transcript = (dist / "isolation.json").read_bytes()
    require(meta["isolation"] == digest(transcript), "isolation report")
    runs = json.loads(transcript)
    require(runs["packages"] == 2 and runs["per_install"] == len(runs["transcript"]) == 35
            and sum(r["exit"] for r in runs["transcript"]) == 8, "interaction coverage")
    return meta


def exact(row, required, label):
    require(set(row) == set(required.split()), label)


def validate(groups, meta):
    sha = meta["compiler"]
    cross = groups["f45"]
    lang = groups["language"]
    require(lang["identity"]["programs"] == {k: cross["binaries"][k] for k in ("static", "orc")}
            and lang["identity"]["commit"] == meta["commit"], "71b")
    exact(lang["suites"], "arithmetic compat edits errors memory multiclock names public ranges source_map widths",
          "71b coverage")
    require(groups["timing/stage69"]["compiler"]["sha256"] ==
            groups["timing/stage69multi"]["tools"]["xdl"]["sha256"] == sha, "69")
    exact(groups["timing/stage69"]["trials"],
          "m1-related m1-reviewed m2-related m2-reviewed m3-related m3-reviewed", "69 modes")
    require(groups["forward"]["compiler"] == groups["banked"]["compiler"] == sha, "70")
    exact(groups["banked"]["cases"], "LineTap RouteLookup", "70 banks")
    for name in ("mcu", "npu"):
        report = groups[name]
        require(report["compiler_sha256"] == sha and report["static_verified"], name)
    exact(groups["mcu"]["runs"], "cache dma irq priority r5 r7hw shared short traps", "MCU")
    exact(groups["npu"]["projects"], "irq irq_retry poll poll_retry", "NPU")
    fpga = groups["fpga"]
    require(fpga["binary"]["sha256"] == sha and fpga["binary"]["static"], "FPGA")
    require(all(fpga.get(k) for k in ("short", "machine", "hardware", "ice", "ecp")), "FPGA suites")
    scale = groups["scale"]
    require(scale["compiler"] == sha, "scale compiler")
    exact(scale["native"], "n4b r6c r8", "native")
    exact(scale["scale"], "r6c_matrix tree n4b_poll r8_handoff", "scale")
    for name in ("mcu", "npu", "fpga", "scale"):
        require(groups[name]["quick"] is False, name + " smoke only")


def collect(work, meta):
    groups, hashes = {}, {}
    for name in ("f45", "timing/stage69", "timing/stage69multi", "forward", "banked",
                 "language", "mcu", "npu", "fpga", "scale"):
        path = work / (name + ".json" if name in ("f45", "scale") else name + "/results.json")
        raw = path.read_bytes()
        groups[name] = json.loads(raw)
        hashes[name] = digest(raw)
    validate(groups, meta)
    require(groups["fpga"]["package"] == {k: meta[k] for k in
            ("commit", "version", "channel", "compiler", "sha256")}, "foreign FPGA kit")
    require(groups["language"]["identity"]["receipt"] == hashes["f45"], "stale language run")
    return dict(package=meta, reports=hashes)

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path)
    cli.add_argument("--package-only", action="store_true")
    cli.add_argument("--replica", type=Path)
    args = cli.parse_args()
    meta = package(args.work)
    if args.package_only:
        print(meta["compiler"])
        return
    if args.replica is None:
        cli.error("pass --replica for independent reconstruction")
    require(args.work.resolve() != args.replica.resolve(), "build directory reused")
    require(package(args.replica) == meta, "rebuild differs")
    print(encode(collect(args.work, meta)).decode(), end="")


if __name__ == "__main__":
    main()
