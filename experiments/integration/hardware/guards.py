"""Replay the historical compact-row and multi-error cases on the real executables."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ...evidence import read_json
from ...stage72 import encode
from ...stage74.report import require
from ...stage88equive.matrix import collect
from ...stage88guard.extra import ARCHIVE, validate
from ...stage88release.prepare import run
from ...stage88stream.ram import ram_source
from ...stage88verify.review import original_seed
from ...stage88verify.rows import ARGS, cases


def probe(programs, work):
    variants = {}
    with TemporaryDirectory(dir=work) as tmp:
        folder = Path(tmp)
        (folder / ARGS[0]).write_bytes(ram_source())
        for label, raw, error in cases(original_seed()):
            (folder / "test").write_text(raw)
            a, b = [run(folder, [exe, *ARGS, "--verify-map", "test"]) for exe in programs.values()]
            require(a == b, label)
            variants[label] = dict(input=sha256(raw.encode()).hexdigest(), expected=error, reply=a)
    return dict(rows=variants, matrix=collect(programs, work))


def review(guards):
    original = read_json(ARCHIVE, "experiments/stage88guard/results/extra.json.gz")
    validate(original)
    require(encode(guards) == encode({key: original[key] for key in ("rows", "matrix")}),
            "changed guard replies")
