"""Check a same-width CPU/RAM probe mix-up at the mapped driver in each RTL dialect."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..n4b.system import prepare as convolution
from ..r6c.system import prepare as dma
from ..rtl_map.audit import require, token
from ..stage7d.measure import digest
from ..stage8b.system_hw.bench import replay


def crossed(work, name, hashes):
    mapping = json.loads((work / "map").read_bytes())
    top = mapping["definitions"][mapping["top"]]
    driver = top["signals"]["mem_rd_data"]["drivers"]["drive"]
    src = (work / top["source"]).read_bytes().splitlines()
    at = driver["source"]
    require(driver["references"] == ["shared.rd_data"] and token(src, at) == b"rd_data"
            and src[at["line"]-1].strip() == b"drive mem_rd_data = shared.rd_data", "probe origin")
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        project = (dma(folder, "pipe", "race") if name == "r6c" else
                   convolution(folder, "irq", compiler=None))
        first, phase, actual, want = next(
            (n, edge, row["rd_data"], row["mem_rd_data"])
            for n, (_, post, pre) in enumerate(project.rows, 1)
            for edge, row in (("before", pre), ("after", post))
            if row and row["rd_data"] != row["mem_rd_data"])
        project.ports.vectors = project.rows[:first]
        error = f"sample {first} {phase}: mem_rd_data={actual:032b} expected {want:032b}"
        results = {}
        for fmt in ("sv", "v"):
            original = work / fmt
            require(digest(original) == hashes[fmt], "wrong RTL")
            lines = original.read_bytes().splitlines(keepends=True)
            site = driver[fmt]
            require(token(lines, site) == b"shared$rd_data", site)
            output = folder / ("input." + fmt)
            output.write_bytes(original.read_bytes())
            replay(output, project)
            row = site["line"] - 1
            lines[row] = (lines[row][:site["column"]-1] + b"cpu$rd_data"
                          + lines[row][site["end_column"]-1:])
            output.write_bytes(b"".join(lines))
            try:
                replay(output, project)
            except ValueError as exc:
                require(str(exc) == error, str(exc))
                results[fmt] = dict(site=site, corrupted=digest(output), error=str(exc))
            else:
                raise ValueError(f"{name} {fmt}: failed to detect an incorrect physical read probe")
    return dict(file=top["source"], source=at, results=results)
