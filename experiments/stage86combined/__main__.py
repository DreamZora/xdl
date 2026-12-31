"""Check the combined program against both edit systems, recovery and four output formats."""
import argparse
import gzip
import json
from pathlib import Path
import signal

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import timeout
from ..stage86first import PATCH
from ..stage86joint.__main__ import run, verify
from . import HERE, GUARD


def review(data):
    manifest = HERE / "joint.json"
    info = json.loads(manifest.read_bytes())
    require(info["session"] == digest(PATCH) and info["guard"] == digest(GUARD), "changed patches")
    verify(data, manifests={"combined": manifest})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("work", "compiler", "out"):
        cli.add_argument("--" + name, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        signal.signal(signal.SIGALRM, timeout)
        data = {"combined": run(args.work.resolve(), "combined", args.compiler.resolve(),
                                manifest=HERE / "joint.json")}
        review(data)
        with args.out.open("xb") as dest:
            dest.write(gzip.compress(encoded(data), mtime=0))
    elif not any(vars(args).values()):
        review(json.loads(gzip.decompress((HERE / "results.json.gz").read_bytes())))
    else:
        cli.error("provide --work, --compiler and --out together")
    print("Verified joint recovery, edits and SerialPort.")
