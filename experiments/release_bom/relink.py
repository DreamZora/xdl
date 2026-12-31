"""Relink the captured Xumi objects against the system libraries chosen by cc."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--libdir", type=Path, help="prefer replacement C library and startup objects")
    cli.add_argument("--output", type=Path, default=Path("xumi-relinked"))
    options = cli.parse_args()
    root = Path(__file__).resolve().parent
    out = options.output.resolve()
    if out.exists():
        cli.error("choose a new output path")
    report = json.loads((root / "inventory.json").read_bytes())
    for name, expected in report["files"].items():
        if sha256((root / name).read_bytes()).hexdigest() != expected:
            cli.error(f"changed material: {name}")
    rust = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
    args = [a.replace("$RUST", rust) for a in json.loads((root / "args.json").read_bytes())]
    args[args.index("-o") + 1] = str(out)
    if options.libdir:
        directory = str(options.libdir.resolve(strict=True)) + "/"
        args = ["-B" + directory, "-L" + directory, *args]
    subprocess.run(["cc", *args], cwd=root, check=True)
    actual = sha256(out.read_bytes()).hexdigest()
    print(actual, out)
    if not options.libdir and actual != report["compiler"]:
        cli.error("relinked executable differs from the reference")


if __name__ == "__main__":
    main()
