"""Replay the historical compact-row and multi-error cases on the real executables."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage72 import encode
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88equive.matrix import collect
from ...stage88guard import HERE as GUARD
from ...stage88guard.extra import validate
from ...stage88release.prepare import run
from ...stage88verify import HERE as VERIFY
from ...stage88stream.ram import ram_source
from ...stage88verify.rows import ARGS, cases


def probe(programs, work):
    variants = {}
    with TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        (folder / ARGS[0]).write_bytes(ram_source())
        for label, raw, error in cases(read(VERIFY / "results/seed.json.gz")):
            (folder / "test").write_text(raw)
            a, b = [run(folder, [exe, *ARGS, "--verify-map", "test"]) for exe in programs.values()]
            require(a == b, label)
            variants[label] = dict(input=sha256(raw.encode()).hexdigest(), expected=error, reply=a)
    return dict(rows=variants, matrix=collect(programs, work))


def review(guards):
    original = read(GUARD / "results/extra.json.gz")
    validate(original)
    require(encode(guards) == encode({key: original[key] for key in ("rows", "matrix")}),
            "changed guard replies")
