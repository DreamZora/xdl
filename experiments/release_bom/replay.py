"""After offline review, prove both link modes against the same installed glibc."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..stage72 import digest, encode, read_members, require
from ..stage84bom.link import sections
from . import VERSIONS
from .review import review


def replay(kit, materials, version, libdir):
    review(kit, materials, version=version)
    return replay_verified(read_members(kit), read_members(materials), version, libdir)


def replay_verified(program, files, version, libdir, *, compiler="xdl"):
    """Relink already authenticated kit and material files, with no archive or receipt lookup."""
    blink = "next.xdl" if compiler == "xdl" else "next.xum"
    links = json.loads(files["inventory.json"])["link"]
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for name in (blink, "short.jsonl"):
            (root / name).write_bytes(program["examples/blink/" + name])

        cmd = [sys.executable, "-I", "relink.py", "--output"]
        subprocess.run([*cmd, "default"], cwd=root, check=True, stdout=subprocess.PIPE)

        # The Ubuntu libm.a linker script contains absolute paths. Redirect
        # the actual archive contributing sections, not that search script.
        copy = root / "replace"
        copy.mkdir()
        expected = {}
        for name, item in links["system"].items():
            if item["package"] == "libc6-dev:amd64":
                data = (libdir / name).read_bytes()
                require(digest(data) == item["sha256"], "different library: " + name)
                destination = copy / ("libm.a" if name.startswith("libm-") else name)
                destination.write_bytes(data)
                expected[destination] = item["sections"]
        require({p.name for p in expected} == {"libm.a", "libc.a", "crti.o", "crtn.o", "rcrt1.o"},
                "unexpected glibc inputs")
        driver = root / "cc"
        driver.write_text('#!/bin/sh\nexec /usr/bin/cc "$@" -Xlinker -Map=relinked.map\n')
        driver.chmod(0o755)
        env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}")
        subprocess.run([*cmd, "redirected", "--libdir", copy], cwd=root, env=env,
                       check=True, stdout=subprocess.PIPE)
        # Only the captured Rust object names are relative to the link directory.
        mapped = sections((root / "relinked.map").read_text().replace(" objects/", f" {root}/objects/"))
        require({p: n for p, n in mapped.items() if p.parent == copy} == expected,
                "replacement inputs or section counts differ")

        for name in ("default", "redirected"):
            exe = root / name
            require(exe.read_bytes() == program[compiler], "different program: " + name)
            run = subprocess.check_output([exe, blink, "-P", "CLK_HZ=6", "--sim", "short.jsonl"], cwd=root)
            require(json.loads(run.splitlines()[-1]) ==
                    dict(checked=5, engine="interpreter", samples=5, status="ok"), "blink")
        obj = next(iter(links["objects"]))
        (root / obj).write_bytes(b"changed")
        bad = subprocess.run([*cmd, "changed"], cwd=root, capture_output=True)
        require(bad.returncode == 2 and f"changed material: {obj}".encode() in bad.stderr
                and not (root / "changed").exists(), "changed object not rejected")
        return dict(version=version, compiler=digest(program[compiler]), changed_object_refused=True,
                    blink_samples=[5, 5], redirected_sections={p.name: n for p, n in expected.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--version", required=True, choices=VERSIONS)
    cli.add_argument("--libdir", type=Path, required=True)
    cli.add_argument("kit", type=Path)
    cli.add_argument("materials", type=Path)
    args = cli.parse_args()
    print(encode(replay(args.kit.read_bytes(), args.materials.read_bytes(), args.version, args.libdir)).decode(), end="")
