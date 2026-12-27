"""Re-run the archived HX1K configuration with no compiler or place-and-route."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..stage33b.__main__ import digest
from ..stage36a import oracle
from ..stage36a.__main__ import decode
from ..stage36c import SOCKET, require
from .replay import FORMATS, HERE


def load_image(report):
    image = gzip.decompress((HERE/"forward.bin.gz").read_bytes())
    for fmt in FORMATS:
        expected = report["hardware"][fmt]["decoded"]["sha256"]["ram.bin"]
        require(sha256(image).hexdigest() == expected, "mismatched configuration")
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cells_sim", type=Path)
    model = parser.parse_args().cells_sim.resolve(strict=True)
    report = json.loads((HERE/"results.json").read_bytes())
    require(digest(model) == report["tools"]["sha256"]["cells_sim"], "wrong model")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        shutil.copyfile(SOCKET/"bench.sv", work/"bench.sv")
        summary = oracle.prepare(work, new=True)
        (work/"ram.bin").write_bytes(load_image(report))
        decoded = decode(work, model, "bypass")
        for fmt in FORMATS:
            require(decoded == report["hardware"][fmt]["decoded"], "bitstream trace changed")
        print(decoded["site"], summary["observations"], decoded["trace"])


if __name__ == "__main__":
    main()
