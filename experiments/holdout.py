"""Read the original submissions at their recorded names, outside the working tree."""
import atexit
from contextlib import ExitStack, contextmanager
from functools import cache

from experiments.evidence import ROOT, read_bytes, snapshot

# Last complete tree before the language and file suffix migration.
RECORDED = "7eaade1561958400400f575d9ec6ba538c078b1ab2cece05d7929679ddc88bf1"


def recorded(path):
    """Keep the path in the checkout explicit, even when the current suffix differs."""
    return read_bytes(RECORDED, path.resolve().relative_to(ROOT))


@contextmanager
def archived(directory):
    """Materialize a Xumi input directory without editing any original source bytes."""
    path = directory.resolve().relative_to(ROOT)
    with snapshot(RECORDED, path) as root:
        folder = root / path
        for pattern, new_suffix in (("*.xdl", ".xum"), ("*.xdl.in", ".xum.in")):
            for source in folder.rglob(pattern):
                current = source.with_name(source.name.removesuffix(pattern[1:]) + new_suffix)
                if current.exists():
                    raise ValueError(f"conflicting archive entries: {source} and {current}")
                source.rename(current)
        yield folder


_open = ExitStack()
atexit.register(_open.close)


@cache
def submitted(directory):
    """Share a read-only snapshot across multiple checks in one process."""
    return _open.enter_context(archived(directory))


@cache
def original(directory):
    """Share an unmodified snapshot for checks that compare historical file names."""
    path = directory.resolve().relative_to(ROOT)
    return _open.enter_context(snapshot(RECORDED, path)) / path
