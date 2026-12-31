"""Collect linker evidence on a byte-identical, independently rebuilt static xdl."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from . import TARGET, digest, output, require

# Keep rustc's normal linker selection. Setting -C linker would itself change build inputs.
DRIVER = """#!/bin/sh
case "$*" in
  *"/libxdl-"*.rlib*) exec "$XDL_REAL_CC" "$@" -Xlinker "-Map=$XDL_MAP" ;;
  *) exec "$XDL_REAL_CC" "$@" ;;
esac
"""


def rebuild(tree, out, expected):
    cc = shutil.which("cc")
    require(cc, "need cc")
    wrapper = tree / "bin/cc"
    wrapper.parent.mkdir()
    wrapper.write_text(DRIVER)
    wrapper.chmod(0o755)
    link = out / "link.map"
    env = dict(os.environ, CARGO_TARGET_DIR=str(tree / "target"), CARGO_NET_OFFLINE="true",
               RUSTFLAGS=f"-C target-feature=+crt-static --remap-path-prefix={tree}=.",
               XDL_REAL_CC=cc, XDL_MAP=str(link), PATH=f'{wrapper.parent}:{os.environ["PATH"]}')
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    if any(c.isspace() for c in str(tree)):
        del env["RUSTFLAGS"]
        env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
            ("-C", "target-feature=+crt-static", f"--remap-path-prefix={tree}=."))
    with (out / "cargo.jsonl").open("xb") as stream:
        subprocess.run(["cargo", "build", "--release", "--locked", "--offline", "--bin", "xdl",
                        "--target", TARGET, "-j2", "--message-format=json"], env=env,
                       stdout=stream, cwd=tree, check=True)
    require((tree / "target" / TARGET / "release/xdl").read_bytes() == expected,
            "recompiled static ELF differs from the installed one")
    require(link.is_file(), "the final link did not produce a map")
    return link.read_text()


def artifacts(records, target, keys, project, *, compiler="xdl"):
    """Identify host and target products by artifact path, not by crate name."""
    roles = defaultdict(set)
    archives = {}
    for row in records:
        if row["reason"] != "compiler-artifact":
            continue
        package = row["package_id"]
        private = package == project
        key = compiler if private else keys[package]
        for item in row["filenames"]:
            path = Path(item)
            kind = "target" if path.is_relative_to(target / TARGET) else "host"
            roles[key].add(kind)
            if kind == "target" and path.suffix == ".rlib":
                require(path not in archives, str(path))
                archives[path] = key
    require("target" in roles[compiler] and compiler in archives.values(), f"missing {compiler} products")
    return roles, archives


def sections(text):
    """Count nonempty LLD input sections (neither byte attribution nor dependency closure)."""
    require(text.splitlines()[0].split() == "VMA LMA Size Align Out In Symbol".split(),
            "unsupported linker map")
    pattern = re.compile(r"\s*[0-9a-f]+\s+[0-9a-f]+\s+([0-9a-f]+)\s+\d+\s+(.+):\(.*\)")
    grouped = Counter()
    for line in text.splitlines()[1:]:
        if ":(" not in line:
            continue
        match = pattern.fullmatch(line)
        require(match, f"invalid map row: {line[:100]}")
        size, source = match.groups()
        if source == "<internal>" or not int(size, 16):
            continue
        path = Path(re.sub(r"\([^()]*\)$", "", source))
        require(path.is_absolute() and path.suffix in (".rlib", ".o", ".a"), str(path))
        grouped[path] += 1
    require(grouped, "empty input section list")
    return grouped


def native(path, notices):
    package, sep, resolved = output("dpkg-query", "-S", path).partition(": ")
    require(sep and resolved == str(path), str(path))
    version = output("dpkg-query", "-W", "-f=${Version}", package)
    notice = Path("/usr/share/doc") / package.split(":")[0] / "copyright"
    notices[f"system/{package}/copyright"] = notice.read_bytes()
    return dict(package=package, version=version)


def link_report(tree, out, files, keys, project, notices):
    text = rebuild(tree, out, files["xdl"])
    sysroot = Path(output("rustc", "--print", "sysroot"))
    rust = sysroot / "lib/rustlib" / TARGET
    docs = sysroot / "share/doc/rust"
    for path in [docs / "COPYRIGHT-library.html", *(docs / "licenses").glob("*.txt")]:
        notices[f"rust/{path.relative_to(docs)}"] = path.read_bytes()
    require("rust/licenses/MIT.txt" in notices and "rust/licenses/Apache-2.0.txt" in notices,
            "Rust runtime notices missing")

    target = tree / "target"
    with (out / "cargo.jsonl").open() as rows:
        roles, archives = artifacts(map(json.loads, rows), target, keys, project)
    linked, runtime, system = {}, {}, {}
    own = 0
    for item, count in sections(text).items():
        row = dict(sections=count)
        if item in archives:
            key = archives[item]
            require(key not in linked, f"duplicate linked archive: {key}")
            linked[key] = row
        elif item.is_relative_to(target / TARGET):
            require(item.name.startswith("xdl-") and item.name.endswith(".rcgu.o"), str(item))
            own += count
        elif item.is_relative_to(rust / "lib"):
            runtime[item.name] = dict(**row, sha256=digest(item.read_bytes()))
        else:
            path = item.resolve(strict=True)
            require(path.is_relative_to("/usr/lib") and path.name not in system, str(path))
            system[path.name] = dict(**row, sha256=digest(path.read_bytes()), **native(path, notices))
    require("xdl" in linked and own and any(k.startswith("libstd-") for k in runtime)
            and "libc.a" in system, "incomplete static link")
    normal = text.replace(str(tree), "$BUILD").replace(str(sysroot), "$RUST")
    records = {key: dict(artifacts=sorted(roles[key]), sections=linked.get(key, {}).get("sections", 0))
               for key in keys.values()}
    return dict(link_map_sha256=digest(normal.encode()), binary_sha256=digest(files["xdl"]),
                cargo=records, xdl_sections=own + linked["xdl"]["sections"],
                rust_runtime=runtime, system=system,
                rustc=output("rustc", "-Vv"), cargo_version=output("cargo", "-V"),
                cc=output("cc", "--version").splitlines()[0],
                readelf=output("readelf", "--version").splitlines()[0])
