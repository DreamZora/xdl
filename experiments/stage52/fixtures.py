"""Translate pinned source file names only in scratch projects for current compiler checks."""
from contextlib import contextmanager
from pathlib import Path
import re
from tempfile import TemporaryDirectory


def name(path):
    path = Path(path)
    if path.name == "xdl.toml":
        return "xumi.toml"
    return re.sub(r"\.xdl(t?)(?=$|\.in$)", r".xum\1", path.name)


def copy_source(source, directory):
    """Project and library references use the same spelling as the staged files."""
    source = Path(source)
    output = Path(directory) / name(source)
    data = source.read_bytes()
    if source.suffix in (".xdl", ".xdlt", ".toml", ".in"):
        data = re.sub(rb'\.xdl(t?)(?=["\'])', rb'.xum\1', data)
        data = re.sub(rb'(?<=["\'/])xdl\.toml(?=["\'])', b'xumi.toml', data)
    with output.open("xb") as stream:
        stream.write(data)
    return output


def copy_fixture(source, destination):
    """Stage editable inputs separately from immutable project locks and reports."""
    source, destination = Path(source), Path(destination)
    destination.mkdir(parents=True)
    for entry in source.iterdir():
        if entry.is_dir():
            copy_fixture(entry, destination / entry.name)
        else:
            # Keep historical locks under their old names. They cannot certify
            # the translated files and must not be installed as Xumi locks.
            copy_source(entry, destination)
    return destination


@contextmanager
def materialize(source):
    """Create a private tree. Never expose it to a historical comparison."""
    with TemporaryDirectory(prefix="xumi-source-") as tmp:
        yield copy_fixture(source, Path(tmp) / "project")
