from pathlib import Path

from ..run import execute
from .runner import run
from .structure import inspect


def prepare(work, compiler):
    ports, args, _ = execute(work, compiler)
    return ports, args, None


if __name__ == "__main__":
    run(["poll"], lambda profile: (prepare, inspect), Path(__file__).with_name("results.json"))
