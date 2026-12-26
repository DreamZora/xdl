"""Build the N3 reset variant in a separate directory, preserving line numbers."""
from hashlib import sha256
from pathlib import Path

from ..full.project import EXAMPLES, LIBS

SOURCES = tuple((EXAMPLES.parent / "mac" if name == "Mul8" else EXAMPLES) / f"{name}.xdl"
                for name in ("TinyTpu", *LIBS))
LICENSE = EXAMPLES / "LICENSE.tiny-tpu"


def synchronous(text: str) -> str:
    """Only transform the six clocked N2 files with the original domain."""
    replacements = [
        ("in rst_n: reset", "in rst: bit"),
        ("domain core = rising(clk) reset async low(rst_n)",
         "// N3 variant. Reset is sampled only at a rising edge."),
        ("sync core {", "sync rising(clk) reset high(rst) {"),
    ]
    for old, new in replacements:
        if text.count(old) != 1:
            raise ValueError(f"expected one N2 declaration: {old}")
        text = text.replace(old, new)
    text = text.replace("rst_n = rst_n", "rst = rst").replace(" @core", "")
    if "rst_n" in text or "@core" in text:
        raise ValueError("unexpected reset or domain reference")
    return text


def materialize(directory: Path) -> list[Path]:
    """Return [TinyTpu, *libraries]. Existing identical copies are reusable."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = []
    for source in (LICENSE, *SOURCES):
        data = source.read_bytes()
        if source != LICENSE and source.stem != "Mul8":
            data = synchronous(data.decode()).encode()
        path = directory / source.name
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError(f"{path} differs from the generated N3 source")
        else:
            path.write_bytes(data)
        if source != LICENSE:
            paths.append(path)
    return paths


def manifest(directory: Path) -> dict:
    """Source provenance includes the unchanged multiplier and license."""
    report = {}
    for path in (LICENSE, *SOURCES):
        before = path.read_bytes()
        after = (directory / path.name).read_bytes()
        report[path.name] = dict(original_sha256=sha256(before).hexdigest(),
                                 generated_sha256=sha256(after).hexdigest(),
                                 lines=len(after.splitlines()))
    return report
