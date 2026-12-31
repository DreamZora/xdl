"""Assemble a deterministic companion archive and relink it against the same system."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from ..evidence import read_bytes
from ..stage18.source import cargo, revision
from ..stage72 import TARGET, archive, digest, encode, read_members, require
from ..stage84bom import inventory, output
from ..stage84bom.link import artifacts, native, sections
from . import BASE, LAST_XDL, LIBC, VERSIONS, glibc_files, package_name, safe, sysroot
from .review import check_release


def legacy_relink():
    return read_bytes(LAST_XDL, "experiments/release_bom/relink.py")


# Fat LTO merges crate objects. Ask only the final rustc process for its
# resolved libraries and forward its JSON artifact notifications to Cargo.
OBSERVER = """#!/bin/sh
case " $* " in *" --crate-name xdl "*) ;; *) exec "$@" ;; esac
case " $* " in
  *" --crate-type bin "*)
    RUSTC_LOG=rustc_metadata::creader=info "$@" 2>"$XDL_RUST_LOG"
    status=$?
    if [ "$status" -ne 0 ]; then cat "$XDL_RUST_LOG" >&2; exit "$status"; fi
    grep '^{' "$XDL_RUST_LOG" >&2 || :
    ;;
  *) exec "$@" ;;
esac
"""


def rebuild(work, tree, expected, version):
    from ..stage18.__main__ import static_environment
    driver = tree / "bin/cc"
    driver.parent.mkdir()
    driver.write_bytes(read_bytes(LAST_XDL, "experiments/release_bom/capture.py"))
    driver.chmod(0o755)
    env = dict(static_environment(tree, version), CARGO_TARGET_DIR=str(tree / "target"), XDL_REAL_CC=shutil.which("cc"),
               PATH=f'{driver.parent}:{os.environ["PATH"]}', XDL_SYSROOT=str(sysroot()),
               XDL_MAP=str(work / "link.map"), XDL_OBJECTS=str(work / "objects"))
    if version == "1.0.1":
        observer = driver.with_name("observe")
        observer.write_text(OBSERVER)
        observer.chmod(0o755)
        env.update(RUSTC_WRAPPER=str(observer), XDL_RUST_LOG=str(work / "rustc.log"))
    with (work / "cargo.jsonl").open("xb") as log:
        subprocess.run(["cargo", "build", "--offline", "--locked", "--release", "--bin", "xdl",
                        "--target", TARGET, "-j2", "--message-format=json"],
                       env=env, cwd=tree, stdout=log, check=True)
    require((tree / "target" / TARGET / "release/xdl").read_bytes() == expected, "compiler mismatch")


def resolved_archives(work):
    """Only use resolved rlibs, excluding search candidates and unloaded crates."""
    log = (work / "rustc.log").read_text(errors="replace")
    _, header, resolved = log.partition("rustc_metadata::creader resolved crates:")
    require(header, "missing rustc resolved crate log")
    return {Path(m[1]) for m in re.finditer(r"^ +rlib: (/[^\n]+\.rlib)$", resolved, re.MULTILINE)}


def link(work, tree, dependencies, entries, notices, *, combined, compiler="xdl"):
    keys, project = inventory(tree, dependencies, notices)
    with (work / "cargo.jsonl").open() as log:
        roles, archives = artifacts(map(json.loads, log), tree / "target", keys, project, compiler=compiler)
    args = json.loads((work / "args.json").read_bytes())
    entries["args.json"] = encode(args)
    objects = {arg for arg in args if arg.endswith(".rcgu.o")}
    require(objects == {"objects/" + p.name for p in (work / "objects").iterdir()}, "link objects")
    system, sections_by_object = {}, {}
    raw_map = (work / "link.map").read_text()
    for obj, count in sections(raw_map).items():
        key = "objects/" + obj.name
        if key in objects:
            require(obj.parent == tree / "target" / TARGET / "release/deps", "unexpected object")
            sections_by_object[key] = count
        else:
            local = obj.resolve(strict=True)
            require(local.is_relative_to("/usr/lib") and obj.name not in system, obj.name)
            system[obj.name] = dict(sections=count, sha256=digest(local.read_bytes()), **native(local, notices))
    require(system["libc.a"]["version"] == LIBC and "libgcc.a" in system and sections_by_object,
            "unexpected static runtime")
    rust = sysroot()
    runtime = rust / "lib/rustlib" / TARGET / "lib"
    rlibs = {p.stem.removeprefix("lib"): p for p in runtime.glob("*.rlib")}
    closure = {p.stem.removeprefix("lib"): key for p, key in archives.items()}
    rust_inputs = {}
    components = {}
    if combined:
        require("-Wl,-z,pack-relative-relocs" in args, "missing packed relocation flag")
        for path in resolved_archives(work):
            if path.parent == runtime:
                rust_inputs[path.stem.removeprefix("lib")] = digest(path.read_bytes())
    for key in sorted(objects):
        entries[key] = (work / key).read_bytes()
        if combined:
            components[key] = dict(origin="fat-lto", sections=sections_by_object.get(key, 0))
            continue
        name = key.split(".")[1]
        if name in rlibs:
            rust_inputs[name] = digest(rlibs[name].read_bytes())
        else:
            require(name in closure or name == compiler or re.fullmatch(r"[a-z0-9]+", name)
                    and key.count(".") == 3, "unknown LTO object: " + key)
        components[key] = dict(origin="rust" if name in rlibs else closure.get(name, compiler),
                               sections=sections_by_object.get(key, 0))
    extras = [Path(arg.replace("$RUST", str(rust))) for arg in args if arg.endswith(".rlib")]
    require(len(extras) == 1 and extras[0].parent == runtime and
            extras[0].name.startswith("libcompiler_builtins-"), "runtime archive")
    rust_inputs[extras[0].stem.removeprefix("lib")] = digest(extras[0].read_bytes())
    require(any(k.startswith("std-") for k in rust_inputs), "missing standard library")
    docs = rust / "share/doc/rust"
    for path in [docs / "COPYRIGHT-library.html", *(docs / "licenses").glob("*.txt")]:
        notices[f"rust/{path.relative_to(docs)}"] = path.read_bytes()
    for name in ("LGPL-2.1", "GPL-2", "GPL-3", "LGPL-3", "GFDL-1.2", "GFDL-1.3", "Artistic"):
        notices[f"common/{name}"] = (Path("/usr/share/common-licenses") / name).read_bytes()
    require("rust/licenses/MIT.txt" in notices and "rust/licenses/Apache-2.0.txt" in notices, "Rust license")
    regular = raw_map.replace(str(tree), "$BUILD").replace(str(rust), "$RUST")
    return dict(system=system, rust_runtime=rust_inputs, objects=components,
                link_map_sha256=digest(regular.encode()), rustc=output("rustc", "-Vv"),
                cargo_version=output("cargo", "-V"), cc=output("cc", "--version").splitlines()[0],
                cargo={k: dict(v, artifacts=sorted(roles[k])) for k, v in dependencies.items()})


def instructions(version):
    template = read_bytes(LAST_XDL, "experiments/release_bom/README.md").decode()
    if version == "1.0.0":
        return template.encode()
    preamble, _, _ = template.partition("## 从编译器源码构建")
    preamble = (preamble.replace("XDL 1.0.0 ", f"XDL {version} ", 1)
                .replace("库存清单", "物料清单").replace("ThinLTO", "全程序链接优化后的"))
    return preamble.encode() + read_bytes(LAST_XDL, "experiments/release_bom/SOURCE-1.0.1.md")


def companion(work, rev, compiler, cache, tree, entries, version):
    dependencies = json.loads((compiler.parent / "dependencies.json").read_bytes())
    notices = {}
    links = link(work, tree, dependencies, entries, notices, combined=version == "1.0.1")
    entries.update({"notices/" + name: data for name, data in notices.items()})
    entries.update(glibc_files(cache))
    entries["relink.py"] = legacy_relink()
    entries["README.md"] = instructions(version)
    if version == "1.0.1":
        links["profile"] = dict(lto="fat", opt_level=2, codegen_units=1, panic="unwind",
                                relocations="RELR")
    report = dict(schema=1, version=version, revision=rev, target=TARGET, compiler=digest(compiler.read_bytes()),
                  glibc_source=BASE, link=links, files={k: digest(v) for k, v in entries.items()})
    entries["inventory.json"] = encode(report)
    safe(entries)
    blob = archive(entries)
    require(read_members(blob) == entries, "archive differs")
    with TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
            tar.extractall(tmp, filter="data")
        subprocess.run([sys.executable, "-I", "relink.py"], cwd=tmp, check=True, stdout=subprocess.DEVNULL)
        require((Path(tmp) / "xdl-relinked").read_bytes() == compiler.read_bytes(), "relink mismatch")
    return blob, report


def build(rev, compiler, out, cache, *, version="1.0.0"):
    package = package_name(version)
    require(revision(rev) == rev and cargo(rev)["package"]["version"] == version, "unfrozen version")
    original = compiler.read_bytes()
    safe({"xdl": original})
    release = json.loads((compiler.parent / "release.json").read_bytes())
    check_release(release, rev, version)
    for key in ("xdl", "dependencies.json", "RIGHTS.md"):
        require(digest((compiler.parent / key).read_bytes()) == release["sha256"][key], key)
    out.mkdir(parents=True)
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        tree = work / "tree"
        raw = subprocess.check_output(["git", "archive", rev, "Cargo.toml", "Cargo.lock",
                                       "build.rs", "src", "examples/*.rs", "RIGHTS.md"])
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            tar.extractall(tree, filter="data")
        files = {"source/" + str(p.relative_to(tree)): p.read_bytes()
                 for p in tree.rglob("*") if p.is_file()}
        require(digest(files["source/RIGHTS.md"]) == release["sha256"]["RIGHTS.md"], "rights differ")
        rebuild(work, tree, original, version)
        blob, report = companion(work, rev, compiler, cache, tree, files, version)
        require(compiler.read_bytes() == original, "compiler changed")
    (out / "inventory.json").write_bytes(encode(report))
    (out / package).write_bytes(blob)
    return dict(revision=rev, compiler=digest(original), archive=digest(blob),
                inventory=digest(encode(report)), files=len(files), relinked=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", choices=VERSIONS, default="1.0.0")
    cli.add_argument("--revision", required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--glibc", type=Path, help="read pinned Ubuntu sources locally instead of downloading")
    args = cli.parse_args()
    result = build(args.revision, args.compiler.resolve(), args.out.resolve(), args.glibc, version=args.version)
    print(encode(result).decode(), end="")
