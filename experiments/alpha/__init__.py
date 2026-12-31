"""Build a Linux release from a pinned Git tree, including offline build and relink inputs."""

from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from experiments.release_bom import BASE, glibc_files, safe, sysroot
from experiments.release_bom.__main__ import link
from experiments.stage72 import TARGET, archive, dependencies, digest, encode, require
from experiments.stage84bom import output
from experiments.stage103.delivery import extract

BLINK = "examples/blink/Blink.xum"
SHORT = "examples/blink/short.jsonl"
BOM = Path("experiments/release_bom")
CODE = ("Cargo.toml", "Cargo.lock", "build.rs", "src", "examples/*.rs")
PROFILE = {"lto": "thin", "opt-level": 2, "codegen-units": 1}


def rights(release):
    product = "XDL" if release.compiler == "xdl" else "Xumi"
    return {"license": "LicenseRef-NCRL-1.0-draft.12", "scope": product + "-owned materials", "tdm-reservation": 1}


def manifest(release):
    return dict(schema=1, channel=release.channel, tag=release.tag, version=release.version,
                target=TARGET, rights=rights(release))


def inputs(release, tree):
    """Read only tracked sources, including the inputs used to derive the two wide vectors."""
    from experiments.iteration.standalone import example_paths, examples
    from experiments.stage136delivery.__main__ import NOTICES, sources

    extract(release.commit, tree, *CODE, *NOTICES)
    code = {str(p.relative_to(tree)): p.read_bytes() for p in tree.rglob("*") if p.is_file()}
    config = tomllib.loads(code["Cargo.toml"].decode())
    pkg = config["package"]
    require(pkg["name"] == release.compiler and pkg["version"] == release.version and not pkg["publish"]
            and pkg["license-file"] == "LICENSE" and config["profile"]["release"] == PROFILE,
            "wrong Cargo profile or license")
    notices = {name: code[name] for name in NOTICES}
    require(all(rights(release)["license"].encode() in data for data in notices.values()), "missing notice")
    suffix = release.source_suffix
    files = {
        "START.md": "experiments/alpha/START.md",
        f"examples/blink/Blink{suffix}": f"examples/blink/compare/Blink{suffix}",
        SHORT: SHORT,
        f"examples/blink/next{suffix}": f"examples/blink/next{suffix}",
    }
    extract(release.commit, tree, "stdlib", *files.values(), *example_paths(suffix=suffix).values(),
            "experiments/alpha/build.sh", "experiments/alpha/MATERIALS.md",
            str(BOM / "capture.py"), str(BOM / "relink.py"))
    with chdir(tree):
        kit = {name: Path(path).read_bytes() for name, path in files.items()}
        kit.update({**notices, **sources(suffix=suffix), **examples(suffix=suffix)})
        code["build.sh"] = Path("experiments/alpha/build.sh").read_bytes()
        materials = {"README.md": Path("experiments/alpha/MATERIALS.md").read_bytes(),
                     "relink.py": (BOM / "relink.py").read_bytes(), **notices}
    # The first release contains literal text, not a template. Only expand the
    # explicit slot so its published documents are still verified byte-for-byte.
    identity = (f"`{release.tag}` · `{release.compiler} {release.version}` · "
                f"[`{release.commit[:12]}`](https://github.com/DreamZora/xumi/commit/{release.commit})").encode()
    slot = f"<!-- {release.compiler.upper()}_RELEASE -->".encode()
    for group, path in ((kit, "START.md"), (materials, "README.md")):
        group[path] = group[path].replace(slot, identity)
    materials.update({"source/" + name: data for name, data in code.items()})
    return kit, materials, config


def compile_static(work, tree):
    """Use the very build script and offline dependencies delivered to the recipient."""
    offline = tree / ".cargo/offline.toml"
    offline.parent.mkdir()
    with offline.open("xb") as out:
        subprocess.run(["cargo", "vendor", "--frozen", "--versioned-dirs", "vendor"],
                       cwd=tree, check=True, stdout=out)
    shutil.copyfile(tree / "experiments/alpha/build.sh", tree / "build.sh")
    driver = work / "bin/cc"
    driver.parent.mkdir()
    shutil.copyfile(tree / BOM / "capture.py", driver)
    driver.chmod(0o755)
    env = dict(os.environ, PATH=f'{driver.parent}:{os.environ["PATH"]}', XUMI_REAL_CC=shutil.which("cc"),
               XUMI_MAP=str(work / "link.map"), XUMI_SYSROOT=str(sysroot()), XUMI_OBJECTS=str(work / "objects"),
               CARGO_HOME=str(work / "empty-cargo"))
    with (work / "cargo.jsonl").open("xb") as log:
        subprocess.run(["sh", "build.sh", "-j3", "--message-format=json"], env=env, cwd=tree,
                       stdout=log, check=True)
    exe = tree / "target" / TARGET / "release/xumi"
    elf = output("readelf", "-h", "-d", "-l", exe, env=dict(os.environ, LC_ALL="C"))
    require("NEEDED" not in elf and "INTERP" not in elf and "X86-64" in elf and
            "DYN (Position-Independent Executable file)" in elf, "expected static Linux x86-64 PIE")
    return exe.read_bytes()


def hashes(files):
    return {name: digest(data) for name, data in files.items()}


def build_once(release, out, cache):
    from experiments.iteration.standalone import PUBLIC
    from . import addon

    out.mkdir()
    if release.addon:
        addon.write(release, out / release.addon)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        tree = work / "tree"
        kit, materials, config = inputs(release, tree)
        with chdir(tree):
            deps = dependencies()
        kit["dependencies.json"] = encode(deps)
        kit[release.compiler] = compile_static(work, tree)
        safe(kit)
        metadata = dict(**manifest(release), commit=release.commit, rustc=output("rustc", "-V"), libraries=PUBLIC,
                        features=config["features"]["default"], lock_sha256=digest(materials["source/Cargo.lock"]),
                        sha256=hashes(kit))
        kit["release.json"] = encode(metadata)
        (out / release.kit).write_bytes(archive(kit))

        notices = {}
        links = link(work, tree, deps, materials, notices, combined=False, compiler=release.compiler)
        materials.update({"notices/" + k: v for k, v in notices.items()})
        materials.update(glibc_files(cache))
        materials["source/.cargo/offline.toml"] = (tree / ".cargo/offline.toml").read_bytes()
        safe(materials)
        # Vendored upstream fixtures may contain their own /home/ paths. Keep
        # them unchanged and check Cargo's per-file inventory against the lock.
        materials.update({"source/" + str(p.relative_to(tree)): p.read_bytes()
                          for p in (tree / "vendor").rglob("*") if p.is_file()})
        inventory = dict(**manifest(release), revision=release.commit, compiler=metadata["sha256"][release.compiler],
                         link=links, glibc_source=BASE, files=hashes(materials))
        materials["inventory.json"] = encode(inventory)
        (out / release.materials).write_bytes(archive(materials))
