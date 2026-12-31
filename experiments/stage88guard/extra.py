"""Replay the 88e row, entity and first-error suites from the same frozen inputs."""
import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88equive.matrix import collect
from ..stage88equive.review import RESULT, verify_matrix
from ..stage88release.prepare import run, save
from ..stage88verify import HERE as BASE
from ..stage88verify.review import rows
from ..stage88stream.ram import ram_source
from ..stage88verify.rows import ARGS, cases
from . import PROGRAMS
from .build import binary, identity


def validate(data):
    require(data["programs"] == PROGRAMS, "changed programs")
    report = read(BASE / "results/rows.json.gz")
    rows(report, read(BASE / "results/seed.json.gz"))
    require(encode(data["rows"]) == encode(report["rows"]), "changed row inputs or replies")
    verify_matrix(data["matrix"])
    require(encode(data["matrix"]) == encode(read(RESULT)["matrix"]), "changed matrix")


def replay(root):
    identity(root)
    programs = {key: binary(root, key) for key in PROGRAMS}
    result = dict(programs=PROGRAMS, rows={}, matrix=collect(programs, root))
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / ARGS[0]).write_bytes(ram_source())
        for label, raw, expected in cases(read(BASE / "results/seed.json.gz")):
            (folder / "test").write_text(raw)
            answers = [run(folder, [exe, *ARGS, "--verify-map", "test"]) for exe in programs.values()]
            require(answers[0] == answers[1], label)
            result["rows"][label] = dict(input=sha256(raw.encode()).hexdigest(),
                                          expected=expected, reply=answers[0])
    identity(root)
    validate(result)
    save(root / "extra.json.gz", result)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    replay(cli.parse_args().root.resolve())
