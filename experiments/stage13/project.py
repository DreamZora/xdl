"""Check parameter failures, optional dependencies, and real library edits."""

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..narrow_fix import library
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from .cases import LIB, SITES, example
from .hardware import FORMATS
from .replay import prepare, simulate


def refusals(binary, historical=False):
    invalid = {
        "XMaskMerge": ["W=0"], "XExtend": ["W=0", "E=0", "E=9"],
        "XNarrow": ["N=1", "N=10", "N=11"], "XRoundRobin": ["W=0"],
        "XStored": ["W=0"], "XFifo": ["W=0", "D=0"],
    }
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, options in invalid.items():
            source = library(LIB / "trial" / f"{name}.xdl", historical)
            (work / source.name).write_bytes(source.read_bytes())
            for override in options:
                result = invoke(work, [binary, source.name], "-P", override)
                code = "E_PARAM" if override.endswith("=0") else "E_CONSTRAINT"
                if (result.returncode != 1 or result.stdout
                        or not re.match(rf"{name}\.xdl:\d+:\d+: {code}:", result.stderr)):
                    raise ValueError(f"expected {code} for {name} {override}: {result.stderr}")
                results[f"{name}/{override}"] = code

        source = LIB / "trial/XLevelSync.xdl"
        (work / source.name).write_text(edit(source.read_text(), "seen_out = sampled", "seen_out = held"))
        result = invoke(work, [binary, source.name])
        if (result.returncode != 1 or result.stdout
                or not all(x in result.stderr for x in ("E_CDC:", "held", "src", "dst"))):
            raise ValueError(f"expected a CDC error: {result.stderr}")
        results["XLevelSync/bypass"] = "E_CDC"
    return results


def cold(work, command):
    outputs = {t: success(invoke(work, command, "--emit", t)) for t in FORMATS}
    outputs["netmap"] = json.loads(success(invoke(work, command, "--emit", "netmap")))
    return outputs


def edits(binary, historical=False):
    case = example()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command, _ = prepare(work, binary, case, historical=historical)
        base = cold(work, command)
        unused = LIB / "trial/XFifo.xdl"
        (work / unused.name).write_bytes(unused.read_bytes())
        more = cold(work, [*command, "--lib", unused.name])
        if (any(more[t] != base[t] for t in FORMATS) or unused.name not in more["netmap"]["sources"]
                or more["netmap"]["definitions"] != base["netmap"]["definitions"]):
            raise ValueError("unused library changed the circuit or escaped dependency tracking")

        path = work / "XStored.xdl"
        old = path.read_text()
        new = edit(old, "!full | ready_out", "ready_out | !full")
        bad = edit(new, "ready_out | !full", "missing | !full")
        affected = {case.name, SITES["slot"]}
        rows = []
        schedule = [("base", old, set(case.graph)), ("hit", old, set()),
                    ("edit", new, affected), ("broken", bad, None),
                    ("repair", new, set()), ("restore", old, affected)]
        message = dict(version=1, top=command[1], libs=command[3::2], emit=[*FORMATS, "netmap"])
        with launch(work, [binary, "--session-v1"]) as proc:
            try:
                for label, source, rebuilt in schedule:
                    path.write_text(source)
                    reply = request(proc, message)
                    if rebuilt is None:
                        d = reply["diagnostic"]
                        err = invoke(work, command)
                        if (reply["ok"] or "artifacts" in reply or d["code"] != "E_NAME"
                                or d["primary"]["file"] != path.name or d["secondary"]["file"] != command[1]
                                or d["instance"] != "LimitStage.slot" or d["params"] != {"W": 9}
                                or err.returncode != 1 or err.stdout or d["message"] not in err.stderr):
                            raise ValueError("broken slot was not attributed to its caller")
                        rows.append(dict(step=label, diagnostic=d))
                        continue
                    clean = cold(work, command)
                    if (not reply["ok"] or set(reply["rebuilt"]) != rebuilt
                            or set(reply["reused"]) != set(case.graph) - rebuilt
                            or reply["artifacts"] != clean or (source == old) != (clean == base)):
                        raise ValueError(f"{label} changed scope or stale output")
                    simulate(work, command, "interpreter", case, None)
                    rows.append(dict(step=label, rebuilt=sorted(rebuilt)))
                finish(proc, 1)  # One deliberate diagnostic in this session.
            finally:
                if proc.poll() is None:
                    proc.kill()
        return rows
