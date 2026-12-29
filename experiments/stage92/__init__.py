"""Cross-file reuse, connection and component validation."""
from pathlib import Path
import subprocess


ADOPTED = "e7146ae8c7a2eabed53fceb5beac8709c9b01fa8425b555ff7320247333e0a59"


def snapshot(work, revision, prefix):
    """Extract the XDL files at the revision whose interfaces were measured."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=Path(__file__).resolve().parents[2])

    for path in git("ls-tree", "-r", "--name-only", revision, prefix).decode().splitlines():
        if path.endswith(".xdl"):
            dest = work / Path(path).relative_to(prefix)
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(git("show", f"{revision}:{path}"))
