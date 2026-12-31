"""Run the recorded Python answers against the renamed development tools."""

from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from experiments.holdout import recorded


def monitors(folder):
    checks = []
    with TemporaryDirectory() as tmp:
        for name in ("explicit", "property"):
            filename = name + ".py"
            source = recorded(folder / "answers" / filename)
            # Adapt the old imports only. Keep every line of the monitor body intact.
            imports, body = source.split(b"def monitor(", 1)
            script = Path(tmp) / filename
            script.write_bytes(imports.replace(b"from xdl_tools.", b"from xumi_tools.")
                               + b"def monitor(" + body)
            checks.append(run_path(str(script), run_name=name)["monitor"])
    return checks
