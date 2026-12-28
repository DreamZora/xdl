"""Cross-check emitted stage 81–82 observations against their independent archives."""
from hashlib import sha256
import json
from pathlib import Path

from ..stage74.report import require
from ..stage82capture.check.__main__ import stable as capture
from ..stage82patch.check.__main__ import stable as patch

HERE = Path(__file__).resolve().parent
ARCHIVES = dict(project="stage81project/results.json", editor="stage81editor/results.json",
                initial="stage82capture/check/initial.json", modified="stage82capture/check/modified.json",
                patch="stage82patch/check/results.json", systems="stage74systems/full.json")


def read(path):
    return json.loads(path.read_bytes())


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def compare(reports, compiler, orc):
    require(set(reports) == set(ARCHIVES), "incomplete reports")
    result = dict(compiler=compiler, orc=orc, observations={})
    for name, filename in ARCHIVES.items():
        ref = read(HERE.parent/filename)
        data = reports[name]
        if name == "patch":
            require(data["identity"]["compiler"] == compiler and data["identity"]["orc"] == orc,
                    "patch program identity")
            expected, actual = patch(ref), patch(data)
        elif name == "editor":
            require(data["compilers"] == [compiler], "editor program identity")
            expected, actual = dict(ref, compilers=[]), dict(data, compilers=[])
        else:
            require(data["compiler"] == compiler, name+" program identity")
            if name in ("initial", "modified"):
                expected, actual = capture(ref), capture(data)
            else:
                expected, actual = dict(ref, compiler=None), dict(data, compiler=None)
        require(fingerprint(expected) == fingerprint(actual), name+" differs from archive")
        result["observations"][name] = fingerprint(actual)
    return result
