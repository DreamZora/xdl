"""Run the frozen input on the earlier library build and reject each native spelling."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage8a.tracking import FORMATS
from ..stage22.project import refusal
from . import HERE, case, sealed
from .__main__ import replay, setup
from .oracle import WIDTHS


def check(exe, design):
    with TemporaryDirectory(prefix="prior50-") as tmp:
        work = Path(tmp)
        cmd, _, files = setup(work, design, "ordinary", None)
        result = replay(work, design, dict(interpreter=exe), cmd, None, False)["interpreter"]
        emit = lambda name: success(invoke(work, [exe, *cmd], "--emit", name))
        outputs = {name: sha256(emit(name).encode()).hexdigest() for name in FORMATS}
        mapping = sha256(emit("netmap").encode()).hexdigest()
        command, _, _ = setup(work, design, "native", None)
        bad = [exe, *command, "--emit", "ir"]
        errors = dict(umul=refusal(work, bad, "E_CALL", "umul/2"))
        path = work / "Ledger.xum"
        path.write_text(path.read_text().replace("umul(count, rate)", "cat(count, rate)"))
        errors["smul"] = refusal(work, bad, "E_CALL", "smul/2")
        return dict(files=files, outputs=outputs, interpreter=result, netmap=mapping, rejected=errors)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    exe = args.baseline.resolve(strict=True)
    sealed()
    builds = digest(exe)
    designs = [case(a, b) for a, b in WIDTHS]
    report = dict(compiler=builds, cases={c.key: check(exe, c) for c in designs})
    require(builds == digest(exe), "earlier compiler changed")
    first = json.loads((HERE / "first.json").read_bytes())
    for name, data in report["cases"].items():
        entry = first["cases"][name+"/ordinary/clean"]
        require(data["interpreter"] == entry["engines"]["interpreter"] and entry["files"] == data["files"],
                f"{name} ordinary replay differs")
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    with args.out.open("x") as dst:
        dst.write(text)
    if args.compare:
        require((HERE / "legacy.json").read_text() == text, "changed earlier evidence")


if __name__ == "__main__":
    main()
