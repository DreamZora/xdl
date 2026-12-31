"""Private Linux candidate, deliberately separate from the stable release protocol."""

from contextlib import chdir
import io
import os
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import tomllib

from experiments.patchkit import EXAMPLES, FEATURES, TARGET_DEPS, VERSION
from experiments.stage18.__main__ import static_environment
from experiments.stage72 import TARGET, archive, dependencies, digest, encode, install, read_members, require
from experiments.stage84bom import check_tree, output
from xumi_tools.catalog import select

KIT = "xdl-stage103-linux-x86_64.tar.gz"
MATERIALS = "xdl-stage103-linux-x86_64-materials.tar.gz"
CODE = ("Cargo.toml", "Cargo.lock", "build.rs", "src", "examples/*.rs", "RIGHTS.md")
LOCAL = {
    "examples/std/LimitStage.xdl", "examples/std/conveyor.jsonl", "examples/std/field.jsonl",
    "examples/std/readout.xdl", "examples/std/readout.jsonl", "examples/user/Use.xdl",
    "examples/user/libs/demo/logic.xdl", "examples/user/libs/demo/probe.xdl",
}
SHIPPED = {
    "examples/std/Field.xdl": "experiments/stage95/range/Field.xdl",
    "examples/std/conveyor.xdl": "experiments/stage93/flow/edit/usinglib/first.xdl",
    **{k: k for k in EXAMPLES | {"RIGHTS.md", "examples/std/Blend.xdl", "examples/std/blend.jsonl"}},
    "README.md": "experiments/stage103/delivery/START.md",
    **{k: "experiments/stage103/delivery/" + k for k in LOCAL},
    **{k: "experiments/patchkit/" + k for k in ("examples/std/short.jsonl", "examples/user/short.jsonl")},
}
# This is the public interface allowlist, independent of the archive and compiler.
PUBLIC = {
    "std.bits": ["mask_merge", "select_range"],
    "std.coding": ["mux", "one_hot_decode"],
    "std.flow": ["cut_ready", "skid", "stored"],
    "std.numeric": ["extend", "narrow", "round_even"],
    "std.queues": ["delay", "fifo", "sync_fifo"],
}
CATALOG = "xdl_tools/catalog/std.toml"


def extract(rev, tree, *paths):
    raw = subprocess.check_output(["git", "archive", rev, "--", *paths])
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        tar.extractall(tree, filter="data")


def build_kit(rev, out):
    """Build from committed inputs only. Packaging does not read the working stdlib."""
    out.mkdir(parents=True)
    with TemporaryDirectory() as folder:
        tree = Path(folder)
        extract(rev, tree, *CODE, "stdlib", CATALOG, *SHIPPED.values())
        config = tomllib.loads((tree / "Cargo.toml").read_text())
        require(config["package"]["version"] == VERSION and not config["package"]["publish"]
                and config["features"]["default"] == FEATURES, "unexpected compiler profile")
        env = dict(static_environment(tree, VERSION), CARGO_TARGET_DIR=str(tree / "target"))
        with chdir(tree):
            deps = encode(dependencies())
            require(digest(deps) == TARGET_DEPS, "review changes to locked target dependencies")
            subprocess.run(["cargo", "build", "--locked", "--offline", "--release", "--bin", "xdl",
                            "--target", TARGET, "-j2"], check=True, env=env)
            binary = tree / "target" / TARGET / "release/xdl"
            elf = output("readelf", "-h", "-d", "-l", binary, env=dict(os.environ, LC_ALL="C"))
            require("NEEDED" not in elf and "INTERP" not in elf and "X86-64" in elf and
                    "DYN (Position-Independent Executable file)" in elf and "(RELR)" in elf,
                    "expected standalone static Linux x86-64 PIE with RELR")
            files = {name: Path(source).read_bytes() for name, source in SHIPPED.items()}
            mapping = tomllib.loads(Path(CATALOG).read_text())["libraries"]
            require(mapping == {k: f"../../stdlib/{k.replace('.', '/')}.xdl" for k in PUBLIC},
                    "catalog differs from approved roots")
            roots = {k: (Path(CATALOG).parent / src).resolve(strict=True) for k, src in mapping.items()}
            with select(binary, roots, []) as standard:
                require({k: sorted(v["exports"]) for k, v in standard.groups.items()} == PUBLIC,
                        "unexpected public interfaces")
                for member in standard.public:
                    standard.signature(member)
                paths = {source.path.relative_to(tree) for source in standard.graph.values() if source.key}
                require(paths == set(Path("stdlib").rglob("*.xdl")), "unreachable or external library source")
                files.update({str(path): path.read_bytes() for path in paths})
            files.update(xdl=binary.read_bytes())
            files["dependencies.json"] = deps
            meta = dict(schema=1, commit=rev, channel="local-candidate", version=VERSION, target=TARGET,
                        features=FEATURES, libraries=PUBLIC, rustc=output("rustc", "-V"),
                        lock_sha256=digest(Path("Cargo.lock").read_bytes()),
                        sha256={k: digest(v) for k, v in files.items()})
            files["candidate.json"] = encode(meta)
    package = out / KIT
    package.write_bytes(archive(files))
    restored = read_members(package.read_bytes())
    require(files == restored, "kit changed during packaging")
    install(restored, out / "kit")
    check_tree(out / "kit", files)
    return files
