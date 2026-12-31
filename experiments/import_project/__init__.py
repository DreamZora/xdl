"""Exercise the original relative-import topology with today's source suffix."""

from ..example_history import ROOT as SNAPSHOT


def import_fixture(directory):
    """Migrate a private working copy; the pinned corpus remains byte-exact."""
    sources = SNAPSHOT / "examples/imports"
    library = SNAPSHOT / "experiments/stdlib"
    for path in (*sources.rglob("*.xdl"), *sources.glob("*.jsonl"),
                 library / "trial.xdl", *(library / "trial").glob("*.xdl")):
        dest = directory / path.relative_to(SNAPSHOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".xdl":
            dest.with_suffix(".xum").write_bytes(path.read_bytes().replace(b'.xdl"', b'.xum"'))
        else:
            dest.write_bytes(path.read_bytes())
    return directory / "examples/imports"
