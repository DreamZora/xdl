"""Run every current public component with only the binary, base runtime and inputs."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..stage103.delivery import PUBLIC, SHIPPED
from ..stage103.delivery.isolate import DESIGNS, playback, standard

CASES = {
    **DESIGNS,
    "position_log": (
        "position_log", 10, {"coding", "flow"},
        {"input_word": "gray_to_binary", "readers": "broadcast", "output_code": "binary_to_gray"},
        dict(clk=1, rst=1, valid=1, code=8, offset=7, ready_binary=1, ready_gray=1),
        dict(ready=1, valid_binary=1, position=8, valid_gray=1, corrected=8),
    ),
}


def isolated_run(root, compiler):
    # No host directories or package manager. Mount only the platform libraries
    # required by the Linux x86-64 release build and its dynamic loader.
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv"]
    for name in ("libgcc_s.so.1", "libc.so.6", "libm.so.6", "ld-linux-x86-64.so.2"):
        path = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64" if name.startswith("ld-") else "/lib/x86_64-linux-gnu"
        prefix += ["--ro-bind", path.resolve(strict=True), f"{dest}/{name}"]
    prefix += ["--ro-bind", compiler, "/xdl", "--ro-bind", root, "/project",
               "--chdir", "/project", "/xdl"]

    def run(*args, data=b"", error=None):
        result = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=60)
        if error is not None:
            if result.returncode != 1 or error.encode() not in result.stderr or result.stdout:
                raise ValueError((args, result))
        elif result.returncode != 0 or result.stderr or not result.stdout:
            raise ValueError((args, result.stderr[:500]))
        return result.stdout

    return run


def check(compiler):
    report = {}
    expected = {name for group in PUBLIC.values() for name in group}
    expected.update(("gray_to_binary", "binary_to_gray", "broadcast"))
    used = set()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        shutil.copytree("stdlib/std", root / "stdlib/std")
        (root / "examples/std").mkdir(parents=True)
        run = isolated_run(root, compiler)
        for top, (stem, _, _, paths, *_) in CASES.items():
            for name in (f"{top}.xdl", f"{stem}.jsonl"):
                path = f"examples/std/{name}"
                shutil.copyfile(SHIPPED.get(path, path), root / path)
            rows, artifacts = standard(root, run, top, designs=CASES)
            used.update(name for path, name in paths.items() if "." not in path)
            report[top] = playback(top, rows, artifacts, designs=CASES)
    if used != expected:
        raise ValueError(f"unexpected or missing public modules: {used ^ expected}")
    return dict(modules=sorted(used), designs=report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True)), indent=2))
