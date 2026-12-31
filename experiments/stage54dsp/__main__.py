"""Replay 52m and 53d via a relocated package and an isolated CLI installation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

from xumi_tools.coverage import require
from ..stage52mapping.__main__ import portable_digests


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKAGE = ROOT/"extensions/ice40/product"
SOURCE = HERE.parent/"stage51timing/Product.xum"
CONTRACT = HERE/"product.toml"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def archive(stage):
    return json.loads((HERE.parent/stage/"results.json").read_bytes())["cases"]


def install(base):
    # Deliberately omit the compatibility entry points and the entire checkout.
    installation = base/"tools"
    shutil.copytree(ROOT/"xumi_tools", installation/"xumi_tools",
                    ignore=shutil.ignore_patterns("__pycache__", "iceproduct", "iceio"))
    directory = base/"external package"
    manifest = tomllib.loads((PACKAGE/"package.toml").read_text())
    for name in ["package.toml", *manifest["files"].values()]:
        (directory/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PACKAGE/name, directory/name)
    env = dict(os.environ, PYTHONPATH=str(installation), PYTHONNOUSERSITE="1")

    def invoke(cwd, *args, status=0, error=None):
        cmd = [sys.executable, "-m", "xumi_tools", "extensions",
               "--extension", os.path.relpath(directory, cwd), *args]
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=240)
        require(proc.returncode == status, (cmd, proc.returncode, proc.stderr[-600:]))
        if error:
            require(error in proc.stderr and not proc.stdout, (error, proc.stderr[-600:]))
            return
        return json.loads(proc.stdout)

    lock = base/"lock.json"
    project = base/"umul"
    record = invoke(project, "--write-lock", lock)
    files = record["packages"]["ice40.product"]["files"]

    def tool(cwd, task, *args, **opts):
        return invoke(cwd, "--locked", lock, "--run", "ice40.product:"+task, "--", *args, **opts)

    # Changing even an unused build input must stop dispatch before executing code.
    for name in ("policy.toml", "nextpnr/up5k.patch"):
        file = directory/name
        original = file.read_bytes()
        file.write_bytes(original+b"\n")
        tool(project, "place", "--help", status=2, error="changed extension lock")
        file.write_bytes(original)
    require(record == invoke(base/"smul", "--locked", lock), "failed to restore package")
    return tool, files


def replay(base, compiler):
    base.mkdir(parents=True)
    for op in ("umul", "smul"):
        (base/op).mkdir()
    tool, files = install(base)
    old_map, old_place = archive("stage52mapping"), archive("stage53dsp")
    contract = digest(CONTRACT)
    mapped = {}
    for op in ("umul", "smul"):
        cwd = base/op
        (cwd/"Product.xum").write_text(SOURCE.read_text().replace("umul(", op+"("))
        shutil.copyfile(CONTRACT, cwd/"product.toml")
        for mode in ("hard", "logic"):
            key = op+"-"+mode
            args = ["Product.xum", "--compiler", compiler, "--out", mode]
            if mode == "logic":
                args.append("--logic")
            row = tool(cwd, "map", *args)
            require(row == tool(cwd, "map", *args, "--check"), "changed mapping delivery")
            known = old_map[key]
            require(row["profile_sha256"] == known["profile"] == files["up5k.toml"]
                    and all(row[k] == known[k] for k in ("backend", "cells", "matches"))
                    and portable_digests(cwd/mode, row) == known["artifacts"], key)
            mapped[key] = dict(backend=row["backend"], cells=row["cells"],
                               netlist=digest(cwd/mode/"mapped.json"))

    cwd = base/"smul"
    for option in ("--target=other", "--r=ram"):
        tool(cwd, "map", "Product.xum", "--out", "bad", option, status=2, error="E_PROFILE")
    (cwd/"fast.toml").write_text(CONTRACT.read_text().replace("20000", "19999"))
    for mode, config, error in (("hard", "fast.toml", "50 MHz"),
                                ("logic", "product.toml", "expected synchronous register")):
        tool(cwd, "place", mode+"/mapped.json", "--target", config, "--layout", "cluster",
             "--out", "bad", status=2, error=error)
    require(not (cwd/"bad").exists(), "published a rejected delivery")

    def trial(key):
        op, name = key.split("/")
        layout, seed = name.split("-")
        cwd = base/op
        expected = dict(old_place[key], target=contract)
        args = ["hard/mapped.json", "--target", "product.toml", "--layout", layout,
                "--seed", seed, "--out", name]
        status = int(expected["status"] == "violated")
        row = tool(cwd, "place", *args, status=status)
        require(row == expected and row["input"] == mapped[op+"-hard"]["netlist"], key)
        for file, checksum in row["products"].items():
            require(digest(cwd/name/file) == checksum, (key, file))
        if seed == "41":
            require(row == tool(cwd, "place", *args, "--check", status=status), key)
        return digest(cwd/name/"setup.json")

    with ThreadPoolExecutor(max_workers=4) as pool:
        routes = dict(zip(old_place, pool.map(trial, old_place), strict=True))
    return dict(files=files, compiler=digest(compiler), contract=contract, mapped=mapped, routes=routes)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    result = replay(args.out.resolve(), args.compiler.resolve(strict=True))
    (args.out/"results.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        require(dict(old, compiler=result["compiler"]) == result, "changed package, mapping or routing")
    print(len(result["mapped"]), "mapped designs and", len(result["routes"]), "routes reproduced")


if __name__ == "__main__":
    main()
