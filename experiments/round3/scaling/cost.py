"""Pair frozen observers with the same masked-ring input; exclude synthesis."""
from hashlib import sha256
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ...round2.known.__main__ import paired
from ...round2.known.observe import references
from ...round2.resources.report import collect
from ...round2.resources.runner import report_pair
from ...stage7d.measure import digest
from . import STRIP, ports
from .build import executable
from .execute import files_for, project
from .oracle import logged
from .transfer import snapshot


def measure(pairs=101):
    binary = executable("current")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        files = files_for("explicit", 4, True)
        previous = collect(snapshot(work, files), files, {}, {})[1]
        edit = files | {"Strip.xdl": "// one new line\n"+STRIP}
        reporting = report_pair(snapshot(work, edit), edit, {}, {}, pairs, previous)
        args = project(work, files, 4)
        data = work / "input.jsonl"
        rows = list(logged(False))
        data.write_text("".join(json.dumps(dict(inputs=row["inputs"] | {"clk": level}))+"\n"
                                for row in rows for level in (0, 1)))
        widths = ports(4, True).outputs
        ref = references(rows, widths)
        cmd = [binary, *args, "--events", data.name, "--batch-size", "128"]
        captures, samples = paired(work, cmd, ref, widths, pairs)
        return dict(python=platform.python_version(), compiler=digest(binary), inputs=digest(data),
                    reporting=reporting, events=len(ref), samples=samples,
                    output={k: dict(bytes=len(p), sha256=sha256(p).hexdigest()) for k, p in captures.items()})


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True))
