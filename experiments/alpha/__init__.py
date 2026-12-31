"""Build the Linux alpha from a pinned Git tree, including offline build and relink inputs."""

from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from experiments.iteration.standalone import CASES, PUBLIC, SHIPPED, examples
from experiments.release_bom import BASE, glibc_files, safe, sysroot
from experiments.release_bom.__main__ import link
from experiments.stage72 import TARGET, archive, dependencies, digest, encode, require
from experiments.stage84bom import output
from experiments.stage103.delivery import extract
from experiments.stage136delivery.__main__ import NOTICES, sources

VERSION = "0.1.0-alpha.1"
TAG = "v0.1.0a1"
RIGHTS = {"license": "LicenseRef-NCRL-1.0-draft.12", "scope": "XDL-owned materials", "tdm-reservation": 1}
KIT = f"xdl-{TAG[1:]}-linux-x86_64.tar.gz"
MATERIALS = KIT.replace(".tar.gz", "-materials.tar.gz")
BLINK = "examples/blink/Blink.xdl"
SHORT = "examples/blink/short.jsonl"
BOM = Path("experiments/release_bom")
CODE = ("Cargo.toml", "Cargo.lock", "build.rs", "src", "examples/*.rs", *NOTICES)
FILES = {
    "START.md": "experiments/alpha/START.md",
    BLINK: "examples/blink/compare/Blink.xdl",
    SHORT: SHORT,
    "examples/blink/next.xdl": "examples/blink/next.xdl",
}
PROFILE = {"lto": "thin", "opt-level": 2, "codegen-units": 1}


def inputs(rev, tree):
    """Read only tracked sources, including the inputs used to derive the two wide vectors."""
    extract(rev, tree, *CODE)
    code = {str(p.relative_to(tree)): p.read_bytes() for p in tree.rglob("*") if p.is_file()}
    config = tomllib.loads(code["Cargo.toml"].decode())
    pkg = config["package"]
    require(pkg["version"] == VERSION and not pkg["publish"] and pkg["license-file"] == "LICENSE"
            and config["profile"]["release"] == PROFILE, "wrong Cargo profile or license")
    notices = {name: code[name] for name in NOTICES}
    require(all(RIGHTS["license"].encode() in data for data in notices.values()), "missing notice")
    example_paths = [f"examples/std/{name}" for top, (stem, *_) in CASES.items()
                     for name in (top + ".xdl", stem + ".jsonl")]
    extract(rev, tree, "stdlib", *FILES.values(), *(SHIPPED.get(p, p) for p in example_paths),
            "experiments/alpha/build.sh", "experiments/alpha/MATERIALS.md",
            str(BOM / "capture.py"), str(BOM / "relink.py"))
    with chdir(tree):
        kit = {name: Path(path).read_bytes() for name, path in FILES.items()}
        kit.update({**notices, **sources(), **examples()})
        code["build.sh"] = Path("experiments/alpha/build.sh").read_bytes()
        materials = {"README.md": Path("experiments/alpha/MATERIALS.md").read_bytes(),
                     "relink.py": (BOM / "relink.py").read_bytes(), **notices}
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
    env = dict(os.environ, PATH=f'{driver.parent}:{os.environ["PATH"]}', XDL_REAL_CC=shutil.which("cc"),
               XDL_MAP=str(work / "link.map"), XDL_SYSROOT=str(sysroot()), XDL_OBJECTS=str(work / "objects"),
               CARGO_HOME=str(work / "empty-cargo"))
    with (work / "cargo.jsonl").open("xb") as log:
        subprocess.run(["sh", "build.sh", "-j3", "--message-format=json"], env=env, cwd=tree,
                       stdout=log, check=True)
    exe = tree / "target" / TARGET / "release/xdl"
    elf = output("readelf", "-h", "-d", "-l", exe, env=dict(os.environ, LC_ALL="C"))
    require("NEEDED" not in elf and "INTERP" not in elf and "X86-64" in elf and
            "DYN (Position-Independent Executable file)" in elf, "expected static Linux x86-64 PIE")
    return exe.read_bytes()


def hashes(files):
    return {name: digest(data) for name, data in files.items()}


def build_once(rev, out, cache):
    out.mkdir()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        tree = work / "tree"
        kit, materials, config = inputs(rev, tree)
        with chdir(tree):
            deps = dependencies()
        kit["dependencies.json"] = encode(deps)
        kit["xdl"] = compile_static(work, tree)
        safe(kit)
        identity = dict(schema=1, channel="alpha", tag=TAG, version=VERSION, target=TARGET, rights=RIGHTS)
        release = dict(**identity, commit=rev, rustc=output("rustc", "-V"), libraries=PUBLIC,
                       features=config["features"]["default"], lock_sha256=digest(materials["source/Cargo.lock"]),
                       sha256=hashes(kit))
        kit["release.json"] = encode(release)
        (out / KIT).write_bytes(archive(kit))

        notices = {}
        links = link(work, tree, deps, materials, notices, VERSION)
        materials.update({"notices/" + k: v for k, v in notices.items()})
        materials.update(glibc_files(cache))
        materials["source/.cargo/offline.toml"] = (tree / ".cargo/offline.toml").read_bytes()
        safe(materials)
        # Vendored upstream fixtures may contain their own /home/ paths. Keep
        # them unchanged and check Cargo's per-file inventory against the lock.
        materials.update({"source/" + str(p.relative_to(tree)): p.read_bytes()
                          for p in (tree / "vendor").rglob("*") if p.is_file()})
        inventory = dict(**identity, revision=rev, compiler=release["sha256"]["xdl"], link=links,
                         glibc_source=BASE, files=hashes(materials))
        materials["inventory.json"] = encode(inventory)
        (out / MATERIALS).write_bytes(archive(materials))
