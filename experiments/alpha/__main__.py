"""Build and verify the Linux x86-64 release and the standalone Xmake addon."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.release_bom import INDEX, SUMMARY, sums
from experiments.release_bom.replay import replay_verified
from experiments.stage72 import encode, install, read_members, require
from experiments.stage84bom import check_tree, output
from . import BLINK, SHORT, addon, build_once, hashes, rights
from .identity import resolve


def exercise_kit(root, trace, release):
    from experiments.iteration.standalone import exercise, isolated_run
    from experiments.stage136delivery.__main__ import catalog, launches

    exe = root / release.compiler
    run = isolated_run(root, exe, runtime=(), trace=trace)
    version = run("--version").decode().strip()
    require(version == release.compiler + " " + release.version, "wrong compiler version")
    run(BLINK, "-P", "CLK_HZ=13", "--sim", SHORT, error="E_DIV")
    rows = list(map(json.loads, run(BLINK, "-P", "CLK_HZ=12", "--sim", SHORT).splitlines()))
    require([row["after"]["led"] for row in rows[:-1]] == [0, 0, 0, 1, 0]
            and rows[-1]["checked"] == 5, "divider or recovery")
    for kind in ("sv", "v", "rtlil", "gates"):
        require(b"Blink" in run(BLINK, "--emit", kind), f"missing Blink: {kind}")
    report = dict(version=version, blink_samples=5, catalog=catalog(run))
    report.update(exercise(root, exe, trace=trace))
    report["isolated_invocations"] = launches(trace)
    return report


def accept(release, first, second, out):
    from .verify import review

    archives = {k: (first / k).read_bytes() for k in release.archives}
    for name, data in archives.items():
        require((second / name).read_bytes() == data, "build drift: " + name)
    if release.addon:
        addon.check(release, archives[release.addon])
    kit, materials = (read_members(archives[name]) for name in (release.kit, release.materials))
    inventory = review(release, kit, materials)
    relink = replay_verified(kit, materials, release.version, Path("/usr/lib/x86_64-linux-gnu"),
                             compiler=release.compiler)
    root = out / "kit"
    install(kit, root)
    check_tree(root, kit)
    isolation = exercise_kit(root, out / "exec.log", release)
    check_tree(root, kit)
    report = dict(version=release.version, tag=release.tag, commit=release.commit, rights=rights(release),
                  builds=2, archives=hashes(archives),
                  inventory=inventory, relink=relink, isolation=isolation,
                  tools={"yosys": output("yosys", "-V"), "iverilog": output("iverilog", "-V").splitlines()[0]})
    (first / SUMMARY).write_bytes(encode(report))
    (first / INDEX).write_bytes(sums(report))
    first.rename(out / "assets")
    return inventory


def build(release, out, cache):
    out.mkdir(parents=True)
    with TemporaryDirectory(dir=out) as temp:
        dirs = [Path(temp) / slot for slot in ("one", "two")]
        with ProcessPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(build_once, release, dest, cache) for dest in dirs]
            for job in jobs:
                job.result()
        return accept(release, *dirs, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    identity = actions.add_parser("identity", help="read canonical release names from a committed version")
    identity.add_argument("revision", help="trusted Git revision")
    identity.add_argument("--tag", help="require this exact tag name")
    pack = actions.add_parser("addon", help="package the Xmake addon without building the compiler")
    pack.add_argument("revision", help="trusted Git revision")
    pack.add_argument("out", type=Path, help="new .tar.gz output file")
    make = actions.add_parser("build")
    make.add_argument("revision", help="trusted Git revision")
    make.add_argument("out", type=Path, help="new output directory")
    make.add_argument("--glibc", required=True, type=Path, help="pinned Ubuntu glibc source directory")
    check = actions.add_parser("verify")
    check.add_argument("revision", help="trusted Git revision")
    check.add_argument("reference", type=Path, help="independently obtained SHA256SUMS")
    check.add_argument("dist", type=Path, help="directory with all downloaded assets")
    args = parser.parse_args()
    try:
        release = resolve(args.revision, getattr(args, "tag", None))
    except ValueError as exc:
        parser.error(str(exc))
    if args.action == "identity":
        report = release.describe()
    elif args.action == "addon":
        try:
            addon.write(release, args.out)
        except (ValueError, FileExistsError) as exc:
            parser.error(str(exc))
        report = release.describe()
    elif args.action == "build":
        if release.compiler != "xumi":
            parser.error("rebuild historical XDL releases from the original checkout")
        report = build(release, args.out.resolve(), args.glibc.resolve(strict=True))
    else:
        from .verify import verify
        report = verify(release, args.reference, args.dist)
    print(encode(report).decode(), end="")


if __name__ == "__main__":
    main()
