"""Capture actual link inputs from an independent build and exercise replacement libraries."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.release_bom import BASE, glibc_files, safe
from experiments.release_bom.__main__ import HERE, instructions, link, rebuild
from experiments.stage72 import TARGET, archive, digest, encode
from . import CODE, MATERIALS, VERSION, build_kit, extract


def build(rev, kit, cache):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        tree = work / "tree"
        extract(rev, tree, *CODE)
        files = {"source/" + str(p.relative_to(tree)): p.read_bytes()
                 for p in tree.rglob("*") if p.is_file()}
        rebuild(work, tree, kit["xdl"], VERSION)
        notices = {}
        info = link(work, tree, json.loads(kit["dependencies.json"]), files, notices, combined=VERSION == "1.0.1")
        files.update({"notices/" + path: data for path, data in notices.items()})
        files.update(glibc_files(cache))
        files["relink.py"] = (HERE / "relink.py").read_bytes()
        files["README.md"] = instructions(VERSION).decode().replace("正式修订", "候选修订").encode()
        report = dict(schema=1, revision=rev, version=VERSION, target=TARGET, channel="local-candidate",
                      compiler=digest(kit["xdl"]), glibc_source=BASE, link=info,
                      files={k: digest(v) for k, v in files.items()})
        files["inventory.json"] = encode(report)
        safe(files)
        return archive(files)


def build_once(rev, out, cache):
    kit = build_kit(rev, out)
    print("Installed", out / "kit/xdl", flush=True)
    blob = build(rev, kit, cache)
    (out / MATERIALS).write_bytes(blob)
