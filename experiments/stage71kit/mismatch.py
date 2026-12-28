"""Reject a rehashed executable swap and wrong dynamic builds using real programs."""
import argparse
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory

from ..stage18.__main__ import archive, digest, require
from ..stage18.source import revision
from ..stage51.kit import check_linkage, unpack, verify
from ..stage51.probes import confirm


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    for key in ("kit", "receipt", "compiler", "jit", "old-kit", "old-compiler"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    data = args.kit.read_bytes()
    receipt = json.loads(args.receipt.read_bytes())
    commit = revision(args.revision)
    meta, files = verify(data, commit, receipt)
    require("reset-budgets" in meta["features"], "expected current features")
    with tarfile.open(args.old_kit) as old:
        files["xdl"] = old.extractfile("xdl").read()
    meta["sha256"]["xdl"] = digest(files["xdl"])
    files["manifest.json"] = json.dumps(meta).encode()
    try:
        verify(archive(files), commit, receipt)
    except ValueError as error:
        require(str(error) == "receipt executable", error)
    else:
        raise ValueError("accepted old static executable with rewritten manifest")
    print("static swap rejected by independent receipt")
    with TemporaryDirectory() as work:
        root = Path(work)
        meta = unpack(root, data, commit, receipt)
        builds = dict(default=args.compiler.resolve(), orc=args.jit.resolve(), static=root/"xdl")
        check_linkage(builds)
        for role, path, expected in [
            ("default", args.old_compiler.resolve(), ("E_TIMING_UNSUPPORTED", "--version")),
            ("default", builds["orc"], ("E_TARGET",)),
            ("orc", builds["default"], ("E_TARGET",)),
        ]:
            try:
                confirm(root, meta, {**builds, role: path})
            except ValueError as error:
                # RC builds may detect the old compiler already at --version.
                reasons = [reason for reason in expected if reason in str(error)]
                require(len(reasons) == 1, error)
                print(role, digest(path.read_bytes())[:12], "rejected at", reasons[0])
            else:
                raise ValueError(f"accepted {path} as {role}")


if __name__ == "__main__":
    main()
