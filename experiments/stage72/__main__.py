"""Package a clean pinned checkout and exercise the installed copy."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from . import compose, digest, encode, install, require, verify
from .isolate import audit


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="new output directory")
    out = cli.parse_args().out.resolve()
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"]), "dirty checkout")
    out.mkdir(parents=True)
    trial = out / "trial.tar.gz"
    raw = subprocess.check_output([sys.executable, "-m", "experiments.stage18",
                                   "--revision", rev, "--out", trial])
    (out / "receipt.json").write_bytes(raw)
    require(json.loads(raw)["sha256"] == digest(trial.read_bytes()), "receipt")
    blob = compose(trial.read_bytes(), rev)
    package = out / "xdl-linux-x86_64.tar.gz"
    package.write_bytes(blob)
    files = verify(package.read_bytes(), digest(blob))
    root = out / "kit"
    install(files, root)
    info = json.loads(files["release.json"])
    run = audit(root)
    (out / "isolation.json").write_bytes(encode(run))
    result = dict(commit=rev, channel=info["channel"], version=info["version"],
                  sha256=digest(blob), compiler=digest(files["xdl"]), trial=digest(trial.read_bytes()),
                  files=len(files), commands=run["per_install"], rejected=run["intentional_errors"],
                  isolation=digest(encode(run)))
    (out / "report.json").write_bytes(encode(result))
    (out / "SHA256SUMS").write_text(f"{digest(blob)}  {package.name}\n")
    print(encode(result).decode())


if __name__ == "__main__":
    main()
