"""Verify the seal and regenerate the independent vectors without invoking XDL."""

from hashlib import sha256
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from oracle import encode, vectors

ROOT = Path(__file__).resolve().parent
EXPECTED = {
    "initial": "3331488a2732f40ab962a119af200c463eda301942a60d0253a0ec14c212c083",
    "modified": "687305c90726f368c4585a237792fe80c30f8b01950a32c9da7b4938df2d7c34",
    "disabled": "b55cd872d612f75ff6cde86bcbdad5f569d7fb8c78676dcc08ac167d65941ba7",
}


def main():
    manifest = ROOT / "SHA256SUMS"
    entries = []
    for path in sorted(ROOT.rglob("*")):
        if path.is_symlink():
            raise ValueError("unexpected symbolic link")
        if path.is_file() and path != manifest and "__pycache__" not in path.parts:
            entries.append(f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(ROOT)}\n")
    if "".join(entries).encode() != manifest.read_bytes():
        raise ValueError("sealed file set or contents differ")
    initial = list(vectors("initial"))
    if encode(initial[:28]).encode() != (ROOT / "project/smoke.jsonl").read_bytes():
        raise ValueError("short trace differs")
    for mode, digest in EXPECTED.items():
        rows = list(vectors(mode))
        if len(rows) != 10101 or sha256(encode(rows).encode()).hexdigest() != digest:
            raise ValueError("independent expectation differs")
        if mode == "disabled":
            for row in rows:
                if row["inputs"].pop("service") != 0:
                    raise ValueError("compatibility input changed")
            if rows != initial:
                raise ValueError("compatibility reference differs")
    print("holdout seal OK")


if __name__ == "__main__":
    main()
