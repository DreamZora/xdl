"""Rebuild the Stage 54 Python binding using the candidate compiler's logical design."""
import json
import sys

from . import xc7
from ..stage54bind import require, run
from ..stage54bind.trials import digest
from .hardware import physical


def reference(case, out, compiler):
    command = [sys.executable, "-m", "xumi_tools", "bind", case.top, "--compiler", compiler,
               *case.arguments(), "--device", case.device, "--out", out]
    if case.device == "ice40":
        for name in ("reg", "gate"):
            command += ["--model", f"ice40.register.{name}={case.models[0]}"]
    elif case.device == "xc7":
        command += ["--model", f"{xc7.BINDING}={case.models[0]}"]
    if case.fault in {"direct", "crossed"}:
        run(*command, "--verify", error="E_SIM")
        require(not out.exists(), f"{out}: failed verification left an output")
        run(*command)
    else:
        run(*command, "--verify")
    report = json.loads((out / "binding.json").read_bytes())
    require({entry["model"]["sha256"] for entry in report["definitions"].values()} ==
            {digest(path) for path in case.models}, "reference model hashes")
    return report, physical(case, out, out / "bound.v")
